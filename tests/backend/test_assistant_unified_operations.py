"""The v4 chat exposes the same document, planning and staff operations as UI/API."""
import asyncio
from contextlib import closing
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.assistant.attachments import SCOPE
from app.assistant.tool_agent_tools import ToolSession
from app.integration.document_worker import claim, process
from app.security.sessions import Principal
from tests.backend.test_assistant import B, assistant_case, confirm, thread
from tests.backend.test_assistant_capabilities import upload as attach
from tests.backend.test_document_analysis_api import BASE, MIME
from tests.backend.test_document_clarifications import schedule_book
from tests.backend.test_management import join, managed
from tests.backend.test_runtime_integration import PREFIX, login, runtime
from tests.backend.test_workbooks import workbook_site


def tool_session(app, client, ids, chat, *, role='chief_engineer', user=None, files=()):
    profile = client.get('/api/v1/auth/session').json()['profile']
    principal = Principal(user or ids['chief'], ids['site'], role, 'Test', 'test@example.test',
                          'Test site', profile['timezone'])
    headers = {
        'cookie': '; '.join(f'{key}={value}' for key, value in client.cookies.items()),
        'x-csrf-token': client.headers.get('X-CSRF-Token', ''),
    }
    SCOPE.set((chat, principal.user_id, principal.site_id, role))
    return ToolSession(app, principal, {'conversation_id': chat}, None, headers, list(files),
                       local_date=date.today())


def action_for(client, chat, observation):
    action_id = observation.result['action_id']
    actions = client.get(B + '/conversations/' + str(chat)).json()['actions']
    return next(row for row in actions if str(row['action_id']) == str(action_id))


def test_v4_definitions_cover_document_planning_and_staff_management(workbook_site, assistant_case, monkeypatch):
    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE', 'mvp')
    _, app, admin, _, ids = workbook_site
    chat = uuid4()
    chief = tool_session(app, admin.chief, ids, chat, files=())
    document_tools = {
        'find_document_analyses', 'read_document_analysis', 'read_document_source_calendar',
        'read_document_clarifications', 'propose_document_clarification', 'read_document_staffing',
        'read_document_candidates', 'read_document_candidate_matches', 'propose_document_candidate_confirm',
        'read_training_plan', 'propose_training_plan_change', 'download_training_plan',
        'propose_document_analysis', 'propose_document_delete',
    }
    staff_tools = {
        'find_staff', 'read_staff', 'read_workforce', 'read_staff_calendar',
        'propose_staff_create', 'propose_staff_edit', 'propose_staff_account_edit',
        'propose_staff_credentials_reset', 'propose_staff_application',
        'read_enrollment', 'propose_enrollment_create',
    }
    assert document_tools | staff_tools <= set(chief.definition)
    specs = {spec['function']['name']: spec['function'] for spec in chief.specs}
    for name in ('propose_staff_create', 'propose_staff_credentials_reset', 'propose_document_delete'):
        assert 'password' not in str(specs[name]['parameters']['properties'])
    engineer = tool_session(app, admin.chief, ids, chat, role='engineer', user=ids['user'])
    assert not (document_tools & set(engineer.definition))
    assert not ({'propose_staff_create', 'propose_staff_account_edit', 'propose_staff_credentials_reset'}
                & set(engineer.definition))
    assert {'find_staff', 'read_staff', 'read_workforce'} <= set(engineer.definition)


@pytest.mark.parametrize('managed', [True], indirect=True)
def test_v4_document_flow_uses_confirmation_clarification_and_training_plan(workbook_site, assistant_case, monkeypatch):
    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE', 'mvp')
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    chat = thread(chief)
    try:
        data, _ = schedule_book()
        file = attach(chief, chat, data, name='Регламент.xlsx')
        tools = tool_session(app, chief, ids, chat, files=[dict(
            attachment_id=file['attachment_id'], mime_type=MIME, original_name='Регламент.xlsx')])
        proposed = asyncio.run(tools.dispatch('propose_document_analysis', dict(command=dict(
            operation='upload', attachment_ids=[file['attachment_id']], external_consent=False))))
        action = action_for(chief, chat, proposed)
        assert action['status'] == 'proposed' and action['arguments']['body']['file']
        confirmed = confirm(chief, action)
        assert confirmed.status_code == 200, confirmed.text
        outcome = confirmed.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        analysis_id = outcome['result']['data']['items'][0]['analysis_id']
        assert process(engine, claim(engine, site_id=ids['site']), app.state.models)

        reads = tool_session(app, chief, ids, chat)
        analyses = asyncio.run(reads.dispatch('find_document_analyses', {}))
        assert any(str(row['analysis_id']) == analysis_id for row in analyses['items'])
        clarifications = asyncio.run(reads.dispatch('read_document_clarifications', dict(analysis_id=analysis_id)))
        duration = next(row for row in clarifications['items'] if row['kind'] == 'duration')
        assert duration['status'] != 'confirmed'

        clarify = tool_session(app, chief, ids, chat)
        proposed = asyncio.run(clarify.dispatch('propose_document_clarification', dict(
            analysis_id=analysis_id, clarification_id=duration['id'], action='confirm', value='20')))
        action = action_for(chief, chat, proposed)
        assert action['tool_name'] == 'document_clarification_resolve'
        confirmed = confirm(chief, action)
        assert confirmed.status_code == 200, confirmed.text
        outcome = confirmed.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'

        plan = tool_session(app, chief, ids, chat)
        proposed = asyncio.run(plan.dispatch('propose_training_plan_change', dict(
            analysis_id=analysis_id, action='calculate')))
        action = action_for(chief, chat, proposed)
        assert action['tool_name'] == 'training_plan_change'
        assert action['arguments']['body']['action'] == 'calculate'
        confirmed = confirm(chief, action)
        assert confirmed.status_code == 200, confirmed.text
        outcome = confirmed.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        read = tool_session(app, chief, ids, chat)
        state = asyncio.run(read.dispatch('read_training_plan', dict(analysis_id=analysis_id)))
        assert state['state'] == 'draft' and state['revision'] >= 1

        delete = tool_session(app, chief, ids, chat)
        proposed = asyncio.run(delete.dispatch('propose_document_delete', dict(analysis_id=analysis_id)))
        action = action_for(chief, chat, proposed)
        assert action['status'] == 'proposed' and action['secret_fields'] == ['password']
        assert action['arguments']['body']['password'] == '__human_secret__'
        assert confirm(chief, action).status_code == 422
        response = confirm(chief, action, secret_values=dict(password=__import__('os').environ['FIXRATE_TEST_PASSWORD']))
        assert response.status_code == 200, response.text
        outcome = response.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        assert chief.get(BASE + '/' + analysis_id).status_code == 404
    finally:
        with engine.begin() as conn:
            conn.execute(text('DELETE FROM training_plan_versions WHERE site_id=:site'), ids)
            conn.execute(text('DELETE FROM site_source_operations WHERE site_id=:site'), ids)
            conn.execute(text('DELETE FROM workbook_analysis_runs WHERE site_id=:site'), ids)


def test_v4_document_delete_reconciles_after_lost_response(workbook_site, assistant_case, monkeypatch):
    from app.assistant import service
    from tests.backend.test_document_extraction import source

    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE', 'mvp')
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    chat = thread(chief)
    analysis_id = None
    try:
        item = chief.post(BASE, data={'request_id': str(uuid4())},
                          files={'file': ('source.xlsx', source(), MIME)}).json()['items'][0]
        analysis_id = item['analysis_id']
        revision = chief.get(BASE + '/' + analysis_id).json()['revision']
        cancelled = chief.post(BASE + '/' + analysis_id + '/cancel', json={
            'request_id': str(uuid4()), 'expected_revision': revision})
        assert cancelled.status_code == 200, cancelled.text
        tools = tool_session(app, chief, ids, chat)
        proposed = asyncio.run(tools.dispatch('propose_document_delete', dict(analysis_id=analysis_id)))
        action = action_for(chief, chat, proposed)
        real, calls = service.invoke, {'count': 0}

        async def lose(app, tool, *args, **kwargs):
            value = await real(app, tool, *args, **kwargs)
            if tool.name == 'document_analysis_delete' and calls['count'] == 0:
                calls['count'] += 1
                raise RuntimeError('synthetic lost response')
            return value

        monkeypatch.setattr(service, 'invoke', lose)
        password = dict(secret_values={'password': __import__('os').environ['FIXRATE_TEST_PASSWORD']})
        first = confirm(chief, action, **password)
        assert first.status_code == 200, first.text
        assert first.json()['status'] == 'uncertain'
        assert chief.get(BASE + '/' + analysis_id).status_code == 404
        monkeypatch.setattr(service, 'invoke', real)
        second = confirm(chief, action, **password)
        assert second.status_code == 200, second.text
        outcome = second.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        assert outcome['result']['data']['analysis_id'] == analysis_id
    finally:
        if analysis_id:
            with engine.begin() as conn:
                conn.execute(text('DELETE FROM training_plan_versions WHERE site_id=:site'), ids)
                conn.execute(text('DELETE FROM site_source_operations WHERE site_id=:site'), ids)
                conn.execute(text('DELETE FROM workbook_analysis_runs WHERE site_id=:site'), ids)


def test_v4_staff_admin_tools_keep_secrets_out_of_proposals_and_confirm_changes(workbook_site, assistant_case, monkeypatch):
    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE', 'mvp')
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    chat = thread(chief)
    password = 'Assistant-Test-Password-2026'
    email = f'assistant-staff-{uuid4().hex[:8]}@example.test'
    tools = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(tools.dispatch('propose_staff_create', dict(
        full_name='Новый сотрудник', email=email, role='executor', is_active=True)))
    action = action_for(chief, chat, proposed)
    assert action['status'] == 'proposed' and action['secret_fields'] == ['password']
    assert action['arguments']['body']['password'] == '__human_secret__'
    assert confirm(chief, action).status_code == 422
    response = confirm(chief, action, secret_values=dict(password=password))
    assert response.status_code == 200, response.text
    outcome = response.json()
    assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
    user_id = outcome['result']['data']['user_id']
    with engine.connect() as conn:
        saved = conn.scalar(text("SELECT row_to_json(a)::text FROM assistant_actions a WHERE action_id=:id"),
                            dict(id=action['action_id']))
        audit = conn.scalar(text("SELECT string_agg(after_snapshot::text,'') FROM audit_events WHERE entity_id=:id"),
                            dict(id=action['action_id']))
    assert password not in (saved or '') + (audit or '')
    assert chief.get(PREFIX + '/management/workforce').json()['staff']

    read = tool_session(app, chief, ids, chat)
    profile = asyncio.run(read.dispatch('read_staff', dict(user_id=user_id)))
    assert profile['email'] == email and profile['account_revision'] >= 1

    edit = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(edit.dispatch('propose_staff_edit', dict(user_id=user_id, is_active=False)))
    action = action_for(chief, chat, proposed)
    assert action['arguments']['body']['expected_revision'] == profile['membership_revision']
    response = confirm(chief, action)
    assert response.status_code == 200, response.text
    outcome = response.json()
    assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'

    account = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(account.dispatch('propose_staff_account_edit', dict(
        user_id=user_id, full_name='Изменённое имя')))
    action = action_for(chief, chat, proposed)
    response = confirm(chief, action)
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'succeeded'
    restored = asyncio.run(tool_session(app, chief, ids, chat).dispatch(
        'read_staff', dict(user_id=user_id)))
    assert restored['full_name'] == 'Изменённое имя' and restored['account_is_active'] is True

    reset = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(reset.dispatch('propose_staff_credentials_reset', dict(user_id=user_id)))
    action = action_for(chief, chat, proposed)
    assert action['secret_fields'] == ['password'] and action['arguments']['body']['password'] == '__human_secret__'
    response = confirm(chief, action, secret_values=dict(password=password + '-new'))
    assert response.status_code == 200, response.text
    assert response.json()['status'] == 'succeeded'

    code = chief.post(PREFIX + '/management/enrollment').json()['code']
    applicant = f'assistant-applicant-{uuid4().hex[:8]}@example.test'
    registered = admin.post('/api/v1/auth/register', json=dict(
        full_name='Заявитель', email=applicant, password=password, company_code=code))
    assert registered.status_code == 201, registered.text
    workforce = chief.get(PREFIX + '/management/workforce').json()
    application = next(row for row in workforce['applications'] if row['email'] == applicant)
    apply = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(apply.dispatch('propose_staff_application', dict(
        application_id=application['application_id'], decision='accepted', role='executor')))
    action = action_for(chief, chat, proposed)
    response = confirm(chief, action)
    assert response.status_code == 200, response.text
    outcome = response.json()
    assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
    staff = chief.get(PREFIX + '/management/workforce').json()['staff']
    assert any(row['user_id'] == application['user_id'] and row['role'] == 'executor' for row in staff)

    enrollment = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(enrollment.dispatch('propose_enrollment_create', {}))
    action = action_for(chief, chat, proposed)
    assert action['tool_name'] == 'enrollment_create'
    response = confirm(chief, action)
    assert response.status_code == 200, response.text
    protected = response.json()['result']['data']
    assert protected['protected_output'] is True and 'code' not in protected
    assert protected['resource']['url'].endswith('/management/enrollment')


def cleanup_document(engine, ids):
    with engine.begin() as conn:
        for table in ('document_clarifications', 'document_clarification_events', 'site_clarification_rules',
                      'training_plan_versions', 'site_source_operations', 'workbook_analysis_runs'):
            conn.execute(text(f'DELETE FROM {table} WHERE site_id=:site'), ids)


@pytest.mark.parametrize('managed', [True], indirect=True)
def test_v4_document_clarification_uses_zero_revision_conflicts_and_verifies_partial_rows(
        workbook_site, assistant_case, monkeypatch):
    from app.assistant import service
    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE', 'mvp')
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    chat = thread(chief)
    try:
        data, _ = schedule_book()
        file = attach(chief, chat, data, name='Уточнения.xlsx')
        tools = tool_session(app, chief, ids, chat, files=[dict(
            attachment_id=file['attachment_id'], mime_type=MIME, original_name='Уточнения.xlsx')])
        proposed = asyncio.run(tools.dispatch('propose_document_analysis', dict(command=dict(
            operation='upload', attachment_ids=[file['attachment_id']], external_consent=False))))
        action = action_for(chief, chat, proposed)
        confirmed = confirm(chief, action)
        assert confirmed.status_code == 200, confirmed.text
        outcome = confirmed.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        analysis_id = outcome['result']['data']['items'][0]['analysis_id']
        assert process(engine, claim(engine, site_id=ids['site']), app.state.models)
        reads = tool_session(app, chief, ids, chat)
        clarifications = asyncio.run(reads.dispatch('read_document_clarifications', dict(analysis_id=analysis_id)))
        unmarked = next(row for row in clarifications['items'] if row['kind'] == 'unmarked')
        duration = next(row for row in clarifications['items'] if row['kind'] == 'duration')
        assert unmarked['revision'] == 0 and duration['revision'] == 0

        clarify = tool_session(app, chief, ids, chat)
        proposed = asyncio.run(clarify.dispatch('propose_document_clarification', dict(
            analysis_id=analysis_id, clarification_id=unmarked['id'], action='confirm',
            option=unmarked['options'][0])))
        action = action_for(chief, chat, proposed)
        assert action['tool_name'] == 'document_clarification_resolve'
        assert action['arguments']['body']['expected_revision'] == 0
        real, raced = service.invoke, {'count': 0}

        async def change_before_dispatch(app, tool, *args, **kwargs):
            if tool.name == 'document_clarification_resolve' and raced['count'] == 0:
                raced['count'] += 1
                with engine.begin() as conn:
                    conn.execute(text("""INSERT INTO document_clarification_events
                        (site_id,analysis_id,clarification_id,scope_key,revision,action,option,payload,actor_id)
                        VALUES (:site,:analysis,:clarification,'all',1,'defer','Отложить',
                                CAST(:payload AS jsonb),:actor)"""),
                        dict(site=ids['site'], analysis=analysis_id, clarification=unmarked['id'],
                             payload='{}', actor=ids['chief']))
            return await real(app, tool, *args, **kwargs)

        monkeypatch.setattr(service, 'invoke', change_before_dispatch)
        conflict = confirm(chief, action)
        monkeypatch.setattr(service, 'invoke', real)
        assert conflict.status_code == 200, conflict.text
        outcome = conflict.json()
        assert outcome['status'] == 'failed' and outcome['result']['status_code'] == 409
        assert raced['count'] == 1

        partial = tool_session(app, chief, ids, chat)
        proposed = asyncio.run(partial.dispatch('propose_document_clarification', dict(
            analysis_id=analysis_id, clarification_id=duration['id'], action='confirm',
            option='Указать длительность', value='20', unit='minutes', rows=[4])))
        action = action_for(chief, chat, proposed)
        assert action['arguments']['body']['expected_revision'] == 0
        assert action['arguments']['body']['rows'] == [4]
        completed = confirm(chief, action)
        assert completed.status_code == 200, completed.text
        outcome = completed.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        after = chief.get(BASE + '/' + analysis_id + '/clarifications').json()
        listed = next(row for row in after['items'] if row['id'] == duration['id'])
        assert listed['status'] != 'confirmed'
        with engine.connect() as conn:
            assert conn.scalar(text("""SELECT count(*) FROM document_clarifications WHERE site_id=:site
                AND clarification_id=:clarification AND status='confirmed' AND revision>=1"""),
                dict(site=ids['site'], clarification=duration['id'])) == 1
    finally:
        cleanup_document(engine, ids)


@pytest.mark.parametrize('managed', [True], indirect=True)
def test_v4_training_plan_change_reconciles_after_lost_response_and_projects_unplaced(
        workbook_site, assistant_case, monkeypatch):
    from app.assistant import service
    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE', 'mvp')
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    chat = thread(chief)
    try:
        data, _ = schedule_book(with_group=True)
        file = attach(chief, chat, data, name='Маршрут.xlsx')
        tools = tool_session(app, chief, ids, chat, files=[dict(
            attachment_id=file['attachment_id'], mime_type=MIME, original_name='Маршрут.xlsx')])
        proposed = asyncio.run(tools.dispatch('propose_document_analysis', dict(command=dict(
            operation='upload', attachment_ids=[file['attachment_id']], external_consent=False))))
        action = action_for(chief, chat, proposed)
        confirmed = confirm(chief, action)
        assert confirmed.status_code == 200, confirmed.text
        outcome = confirmed.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        analysis_id = outcome['result']['data']['items'][0]['analysis_id']
        assert process(engine, claim(engine, site_id=ids['site']), app.state.models)

        plan = tool_session(app, chief, ids, chat)
        proposed = asyncio.run(plan.dispatch('propose_training_plan_change', dict(
            analysis_id=analysis_id, action='calculate')))
        action = action_for(chief, chat, proposed)
        assert action['tool_name'] == 'training_plan_change'
        assert action['arguments']['body']['action'] == 'calculate'
        real, calls = service.invoke, {'count': 0}

        async def lose(app, tool, *args, **kwargs):
            value = await real(app, tool, *args, **kwargs)
            if tool.name == 'training_plan_change' and calls['count'] == 0:
                calls['count'] += 1
                raise RuntimeError('synthetic lost response')
            return value

        monkeypatch.setattr(service, 'invoke', lose)
        first = confirm(chief, action)
        assert first.status_code == 200, first.text
        assert first.json()['status'] == 'uncertain'
        read = tool_session(app, chief, ids, chat)
        state = asyncio.run(read.backend('training_plan_read', path={'analysis_id': analysis_id}, query={}))
        assert state['revision'] == 1 and state['state'] == 'draft' and state['unplaced']
        assert all('title' not in item and 'kind' not in item
                   for item in state['jobs'] + state['unplaced'])
        monkeypatch.setattr(service, 'invoke', real)
        second = confirm(chief, action)
        assert second.status_code == 200, second.text
        outcome = second.json()
        assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
        assert outcome['result']['data']['revision'] == 1
        assert outcome['result']['data']['request_id'] == action['arguments']['body']['request_id']
    finally:
        cleanup_document(engine, ids)


@pytest.mark.parametrize('managed', [True], indirect=True)
def test_v4_management_actions_reconcile_after_lost_receipt_and_readback_failure(
        workbook_site, assistant_case, monkeypatch):
    from fastapi import HTTPException
    from app.assistant import service, tools as assistant_tools
    monkeypatch.setenv('FIXRATE_PERMISSION_PROFILE', 'mvp')
    engine, app, admin, _, ids = workbook_site
    chief = admin.chief
    chat = thread(chief)
    password = 'Assistant-Test-Password-2026'
    email = f'assistant-reconcile-{uuid4().hex[:8]}@example.test'
    tools = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(tools.dispatch('propose_staff_create', dict(
        full_name='Повторный сотрудник', email=email, role='executor', is_active=True)))
    action = action_for(chief, chat, proposed)
    real, calls = service.invoke, {'staff_create': 0}

    async def lose_staff_create(app, tool, *args, **kwargs):
        value = await real(app, tool, *args, **kwargs)
        if tool.name == 'staff_create' and calls['staff_create'] == 0:
            calls['staff_create'] += 1
            raise RuntimeError('synthetic lost receipt')
        return value

    monkeypatch.setattr(service, 'invoke', lose_staff_create)
    first = confirm(chief, action, secret_values=dict(password=password))
    assert first.status_code == 200, first.text
    assert first.json()['status'] == 'uncertain'
    monkeypatch.setattr(service, 'invoke', real)
    second = confirm(chief, action)
    assert second.status_code == 200, second.text
    outcome = second.json()
    assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
    user_id = outcome['result']['data']['user_id']
    assert outcome['result']['data']['revision'] >= 1

    account = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(account.dispatch('propose_staff_account_edit', dict(
        user_id=user_id, full_name='Новое имя после сверки')))
    action = action_for(chief, chat, proposed)
    real_read, read_calls = assistant_tools.invoke, {'count': 0}

    async def fail_readback(app, tool, *args, **kwargs):
        if tool.name == 'staff_read':
            read_calls['count'] += 1
            if read_calls['count'] >= 2:
                raise HTTPException(503, 'synthetic readback failure')
        return await real_read(app, tool, *args, **kwargs)

    monkeypatch.setattr(assistant_tools, 'invoke', fail_readback)
    first = confirm(chief, action)
    assert first.status_code == 200, first.text
    assert first.json()['status'] == 'uncertain'
    monkeypatch.setattr(assistant_tools, 'invoke', real_read)
    second = confirm(chief, action)
    assert second.status_code == 200, second.text
    outcome = second.json()
    assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
    assert outcome['result']['data']['full_name'] == 'Новое имя после сверки'

    reset = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(reset.dispatch('propose_staff_credentials_reset', dict(user_id=user_id)))
    action = action_for(chief, chat, proposed)
    reset_revision = action['arguments']['body']['expected_revision']
    calls['reset'] = 0

    async def lose_reset(app, tool, *args, **kwargs):
        value = await real(app, tool, *args, **kwargs)
        if tool.name == 'staff_credentials_reset' and calls['reset'] == 0:
            calls['reset'] += 1
            raise RuntimeError('synthetic lost receipt')
        return value

    monkeypatch.setattr(service, 'invoke', lose_reset)
    first = confirm(chief, action, secret_values=dict(password=password + '-reconciled'))
    assert first.status_code == 200, first.text
    assert first.json()['status'] == 'uncertain'
    monkeypatch.setattr(service, 'invoke', real)
    second = confirm(chief, action)
    assert second.status_code == 200, second.text
    outcome = second.json()
    assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
    assert outcome['result']['data']['revision'] == reset_revision + 1

    code = chief.post(PREFIX + '/management/enrollment').json()['code']
    applicant = f'assistant-reconcile-app-{uuid4().hex[:8]}@example.test'
    registered = admin.post('/api/v1/auth/register', json=dict(
        full_name='Заявитель для сверки', email=applicant, password=password, company_code=code))
    assert registered.status_code == 201, registered.text
    workforce = chief.get(PREFIX + '/management/workforce').json()
    application = next(row for row in workforce['applications'] if row['email'] == applicant)
    apply = tool_session(app, chief, ids, chat)
    proposed = asyncio.run(apply.dispatch('propose_staff_application', dict(
        application_id=application['application_id'], decision='accepted', role='executor')))
    action = action_for(chief, chat, proposed)
    calls['application'] = 0

    async def lose_application(app, tool, *args, **kwargs):
        value = await real(app, tool, *args, **kwargs)
        if tool.name == 'application_decide' and calls['application'] == 0:
            calls['application'] += 1
            raise RuntimeError('synthetic lost receipt')
        return value

    monkeypatch.setattr(service, 'invoke', lose_application)
    first = confirm(chief, action)
    assert first.status_code == 200, first.text
    assert first.json()['status'] == 'uncertain'
    monkeypatch.setattr(service, 'invoke', real)
    second = confirm(chief, action)
    assert second.status_code == 200, second.text
    outcome = second.json()
    assert outcome['status'] == 'succeeded' and outcome['result']['verification']['status'] == 'confirmed'
    assert outcome['result']['data']['status'] == 'accepted'
    staff = chief.get(PREFIX + '/management/workforce').json()['staff']
    assert any(row['user_id'] == application['user_id'] and row['role'] == 'executor' for row in staff)

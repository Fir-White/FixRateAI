"""Conservative business postconditions, independent of model and HTTP success.

Verification never dispatches a mutation. Unknown operations and unreadable or
concurrently changed resources remain unverified. Public evidence contains only
hashes of resource identities, revisions, states and comparison outcomes.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from uuid import UUID

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

EQUIPMENT = {'equipment_create', 'equipment_edit'}
TASKS = {'task_assign', 'task_cancel', 'task_start', 'report_save', 'report_submit', 'report_review', 'report_attach_and_submit'}
SUPPORTED = EQUIPMENT | TASKS | {'staff_edit', 'staff_create', 'staff_account_edit', 'staff_credentials_reset', 'application_decide', 'component_edit', 'component_install', 'component_replace', 'procurement_line_save', 'procurement_reminder_save', 'component_reminder_save', 'catalog_decision', 'instruction_generate',
                                 'document_analysis_create','document_analysis_existing','document_analysis_cancel','document_analysis_retry','document_analysis_undo','document_analysis_delete','document_candidate_confirm','document_clarification_resolve','training_plan_change',
                                 'workbook_instruction_apply', 'workbook_operation_apply', 'task_instruction_change_confirm',
                                  'started_instruction_propose', 'started_instruction_confirm', 'workbook_delete',
                                    'workbook_row_links_save','workbook_norm_decide','portfolio_monthly_assembly',
                                    'planning_workspace_create','planning_workspace_update','planning_workspace_select_plan'}
_SUMMARIES = {
    'confirmed': 'Изменение проверено по сохранённому состоянию.',
    'failed': 'Сохранённое состояние не подтверждает запрошенное изменение.',
    'unverified': 'Результат записи требует дополнительной проверки; повторять запись автоматически нельзя.',
}


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        return None


def _revision(value):
    return value if type(value) is int and value > 0 else None


def _instant(value):
    try:
        result = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result.astimezone(timezone.utc) if result.tzinfo is not None else None
    except (ValueError, TypeError, AttributeError):
        return None


def _equal(left, right, field=''):
    if field.endswith('_at') or field in ('scheduledStart', 'scheduledEnd'):
        return left is None and right is None or _instant(left) is not None and _instant(left) == _instant(right)
    if field in ('value', 'person_hours'):
        if left is None or right is None:
            return left is right
        try:
            return Decimal(str(left)).is_finite() and Decimal(str(left)) == Decimal(str(right))
        except InvalidOperation:
            return False
    if isinstance(left, (UUID, date, datetime)):
        left = str(left)
    if isinstance(right, (UUID, date, datetime)):
        right = str(right)
    return left == right


def _unwrap(value):
    # Only the two explicit assistant result envelopes are accepted. Arbitrary
    # nested objects, tool text and model-generated success flags are not receipts.
    for _ in range(2):
        if not isinstance(value, dict):
            return None
        if 'data' in value and set(value) <= {'data', 'navigate_to', 'verification'}:
            value = value['data']
        else:
            return value
    return value if isinstance(value, dict) and 'data' not in value else None


def _facts(value):
    value = _unwrap(value)
    if not isinstance(value, dict):
        return {'shape': 'missing'}
    task = value.get('task') if isinstance(value.get('task'), dict) else value
    execution = value.get('execution') if isinstance(value.get('execution'), dict) else {}
    decision = value.get('decision') if isinstance(value.get('decision'), dict) else {}
    facts = {'id': _uuid(task.get('workspace_id') or task.get('document_id') or task.get('component_id') or task.get('equipment_id') or task.get('id') or task.get('user_id') or task.get('draft_id')),
             'revision': _revision(task.get('revision'))}
    states = {'active', 'under_repair', 'retired', 'draft', 'assigned', 'in_progress',
              'submitted', 'accepted', 'rework_required', 'cancelled'}
    state = task.get('state', task.get('status'))
    if isinstance(state, str) and state in states:
        facts['state'] = state
    facts['execution_id'] = _uuid(execution.get('id'))
    facts['decision_id'] = _uuid(decision.get('id'))
    if decision.get('verdict') in ('accepted', 'rejected'):
        facts['verdict'] = decision['verdict']
    return facts


def _outcome(status, reason, before, receipt, after, checks=()):
    evidence = {}
    for label, value in (('before', before), ('receipt', receipt), ('after', after)):
        if value is not None:
            payload = json.dumps(_facts(value), sort_keys=True, separators=(',', ':')).encode()
            evidence[label + '_sha256'] = sha256(payload).hexdigest()
    if checks:
        evidence['checks_sha256'] = sha256(json.dumps(list(checks), separators=(',', ':')).encode()).hexdigest()
    return {'status': status, 'reason': reason, 'summary': _SUMMARIES[status], 'evidence': evidence}


def _equipment_checks(name, body, before, value):
    from app.schemas.management import EquipmentCreate
    checks = []
    wanted = {key: val for key, val in body.items() if key != 'expected_revision'}
    if name == 'equipment_create':
        wanted = EquipmentCreate.model_validate_json(json.dumps(body, default=str)).model_dump(mode='json')
    for field, requested in wanted.items():
        if field == 'data_origin':
            actual = value.get('properties', {}).get('data_origin') if isinstance(value.get('properties'), dict) else None
        elif field == 'properties':
            actual = value.get('properties')
            requested = dict(requested)
            requested['data_origin'] = body.get('data_origin', requested.get('data_origin',
                before.get('properties', {}).get('data_origin', 'customer') if before else 'customer'))
        else:
            actual = value.get(field)
        checks.append(field in value or field == 'data_origin')
        checks.append(_equal(actual, requested, field))
    if name == 'equipment_edit' and before:
        for field in ('system_id', 'equipment_type_id', 'parent_equipment_id', 'asset_code', 'name',
                      'serial_number', 'commissioned_on', 'location', 'status', 'properties'):
            if field not in body and field in before:
                if field == 'properties' and 'data_origin' in body:
                    expected = dict(before[field], data_origin=body['data_origin'])
                else:
                    expected = before[field]
                checks.append(field in value and _equal(expected, value[field], field))
    return checks


def _report_checks(body, before, value):
    execution = value.get('execution')
    if not isinstance(execution, dict):
        return [False]
    checks = [execution.get('state') == 'draft', execution.get('narrative') == body.get('narrative')]
    checklist = execution.get('checklist')
    if not isinstance(checklist, list) or not all(isinstance(item, dict) for item in checklist):
        return [False]
    answers = {str(item.get('id')): item.get('answer') for item in checklist}
    requested = body.get('answers')
    if not isinstance(requested, dict):
        return [False]
    checks.extend(str(key) in answers and answers[str(key)] == val for key, val in requested.items())
    previous = before.get('execution') if isinstance(before, dict) else None
    if isinstance(previous, dict):
        checks.append(execution.get('id') == previous.get('id'))
        checks.extend(answers.get(str(item.get('id'))) == item.get('answer')
                      for item in previous.get('checklist', []) if str(item.get('id')) not in requested)
        checks.append(execution.get('photos') == previous.get('photos'))
    actual = execution.get('actual')
    desired = body.get('actual')
    if desired is None:
        checks.append(actual == {})
    elif isinstance(actual, dict) and isinstance(desired, dict):
        checks.extend(_equal(actual.get(key), desired.get(key), key)
                      for key in ('started_at', 'performed_at', 'person_hours'))
    else:
        checks.append(False)
    readings = execution.get('readings')
    desired_readings = body.get('readings', [])
    if not isinstance(readings, list) or not isinstance(desired_readings, list) or len(readings) != len(desired_readings):
        checks.append(False)
    else:
        for wanted in desired_readings:
            checks.append(isinstance(wanted, dict) and any(isinstance(row, dict) and all(
                field in row and _equal(row[field], wanted.get(field), field)
                for field in ('equipment_id', 'parameter_code', 'value', 'unit', 'measured_at', 'phase')) for row in readings))
    return checks


def _task_checks(name, body, before, value):
    task = value.get('task')
    if not isinstance(task, dict):
        return [False]
    execution = value.get('execution')
    states = {'task_cancel': 'cancelled', 'task_start': 'in_progress', 'report_save': 'in_progress',
              'report_submit': 'submitted', 'report_review': 'accepted' if body.get('verdict') == 'accepted' else 'rework_required'}
    checks = []
    if name == 'task_assign':
        expected_state = 'rework_required' if before and before.get('task', {}).get('state') in ('in_progress', 'rework_required') else 'assigned'
        checks.append(task.get('state') == expected_state)
        wanted = body.get('executor_ids')
        found = task.get('assignees')
        checks.append(isinstance(wanted, list) and bool(wanted) and isinstance(found, list)
                      and all(isinstance(item, dict) for item in found)
                      and {_uuid(item.get('executorId')) for item in found} == {_uuid(item) for item in wanted}
                      and None not in {_uuid(item) for item in wanted})
        checks.extend(_equal(task.get(field), body.get(key), key)
                      for field, key in (('scheduledStart', 'start_at'), ('scheduledEnd', 'end_at')))
    else:
        checks.append(task.get('state') == states[name])
    if name in ('task_start', 'report_save', 'report_submit', 'report_review'):
        if not isinstance(execution, dict):
            return [False]
        checks.extend((_uuid(execution.get('id')) is not None,
                       execution.get('taskId') == task.get('id'), task.get('activeExecutionId') == execution.get('id')))
    previous = before.get('execution') if isinstance(before, dict) else None
    if name == 'task_start':
        checks.append(execution.get('state') == 'draft')
        if isinstance(previous, dict):
            checks.append(execution.get('id') != previous.get('id'))
    if name == 'report_save':
        checks.extend(_report_checks(body, before, value))
    if name == 'report_submit':
        checks.extend((execution.get('state') == 'submitted', _instant(execution.get('submittedAt')) is not None))
        if isinstance(previous, dict):
            checks.append(execution.get('id') == previous.get('id'))
            checks.extend(execution.get(field) == previous.get(field) for field in ('narrative', 'checklist', 'photos', 'readings'))
    if name == 'report_review':
        decision = value.get('decision')
        if not isinstance(decision, dict) or body.get('verdict') not in ('accepted', 'rejected'):
            return [False]
        checks.extend((_uuid(decision.get('id')) is not None, decision.get('taskId') == task.get('id'),
                       decision.get('executionId') == str(body.get('execution_id')),
                       execution.get('id') == str(body.get('execution_id')), decision.get('verdict') == body['verdict'],
                       decision.get('reason') == str(body.get('reason', '')).strip(),
                       _instant(decision.get('decidedAt')) is not None))
    if name == 'task_cancel':
        checks.append(task.get('assignees') == [])
    return checks


def _assembly_postcondition(arguments, receipt, after):
    after = after.get('record') or {}
    def result(status, reason, checks=()):
        return _outcome(status, reason, None, receipt, after, checks)
    body = arguments['body']
    identity = _uuid(receipt.get('draft_id'))
    annual = arguments.get('path', {}).get('identity')

    def ref(value):
        return _uuid(value.get('draft_id')), _revision(value.get('revision'))

    origin = receipt.get('monthly_assembly') or {}
    requested = {ref(row) for row in body.get('months', [])}
    actual = {ref(row) for row in origin.get('months', [])}
    checks = [bool(identity) and identity != _uuid(annual), receipt == after, receipt.get('revision') == 1,
              receipt.get('parent_revision') is None, receipt.get('status') == 'draft',
              receipt.get('title') == body.get('title'), receipt.get('reason') == body.get('reason'),
              ref(origin.get('annual') or {}) == (_uuid(annual), _revision(body.get('annual_revision'))),
              actual == requested and bool(actual) and all(a and r for a,r in actual),
              receipt.get('ready_for_real_plan') is False]
    outcome = result('confirmed' if all(checks) else 'failed',
                     'assembly_readback' if all(checks) else 'postcondition_mismatch', checks)
    if outcome['status'] == 'confirmed':
        outcome['summary'] = 'Годовой черновик сохранён. Выпуск недоступен; календарь не изменён.'
    return outcome


def _staff_postcondition(arguments, receipt, before, after):
    """Membership PUT has a revision-only receipt, never a resource identity.

    Bind the actual scoped read to the validated path and preflight snapshot.
    The account flag and the membership flag are independent server facts.
    """
    def result(status, reason, checks=()):
        return _outcome(status, reason, before, receipt, after, checks)
    body = arguments['body']
    path = arguments.get('path', {})
    identity = _uuid(path.get('user_id')) if isinstance(path, dict) else None
    if not identity:
        return result('unverified', 'command_identity_missing')
    if not isinstance(before, dict):
        return result('unverified', 'before_snapshot_required')
    if _uuid(before.get('user_id')) != identity:
        return result('unverified', 'before_identity_missing_or_mismatched')
    if _uuid(after.get('user_id')) != identity:
        return result('unverified', 'readback_identity_missing_or_mismatched')
    revision = _revision(body.get('expected_revision'))
    if revision is None:
        return result('unverified', 'expected_revision_missing')
    if _revision(before.get('revision')) != revision:
        return result('unverified', 'before_revision_mismatch')
    if _revision(receipt.get('revision')) != revision + 1:
        return result('unverified', 'receipt_revision_mismatch')
    if _revision(after.get('revision')) != revision + 1:
        return result('unverified', 'readback_revision_changed')
    from app.schemas.management import EmploymentEdit
    try:
        wanted = EmploymentEdit.model_validate_json(json.dumps(body, default=str)).model_dump(mode='json', exclude_unset=True)
    except (ValueError, TypeError):
        return result('unverified', 'invalid_command')
    fields = ('role', 'membership_is_active', 'account_is_active', 'is_active',
              'employed_from', 'employed_until', 'full_name', 'email')
    flags = ('membership_is_active', 'account_is_active', 'is_active')
    if any(field not in value for value in (before, after) for field in fields) or any(
            type(value[field]) is not bool for value in (before, after) for field in flags):
        return result('unverified', 'unsupported_result_shape')
    checks = [after['role'] == wanted['role'],
              after['membership_is_active'] is wanted['is_active'],
              after['is_active'] is (after['membership_is_active'] and after['account_is_active']),
              before['is_active'] is (before['membership_is_active'] and before['account_is_active'])]
    for field in ('employed_from', 'employed_until'):
        checks.append(_equal(after[field], wanted[field] if field in wanted else before[field], field))
    checks.extend(_equal(after[field], before[field], field)
                  for field in ('full_name', 'email', 'account_is_active'))
    if not all(checks):
        return result('failed', 'postcondition_mismatch', checks)
    return result('confirmed', 'postcondition_verified', checks)


def _component_postcondition(arguments, receipt, before, after):
    def result(status, reason, checks=()):
        return _outcome(status, reason, before, receipt, after, checks)
    from app.schemas.registry import ComponentMetadata
    try:
        command=ComponentMetadata.model_validate(arguments['body'])
    except ValidationError:
        return result('unverified','invalid_component_command')
    identity=_uuid(arguments.get('path',{}).get('component_id'))
    equipment=_uuid(receipt.get('equipment_id'))
    if not identity or not equipment or any(row.get('component_id')!=identity or row.get('equipment_id')!=equipment for row in (receipt,after)):
        return result('unverified','readback_identity_missing_or_mismatched')
    revision=command.expected_revision+1
    if _revision(receipt.get('revision'))!=revision or _revision(after.get('revision'))!=revision:
        return result('unverified','readback_revision_changed')
    expected=command.model_dump(mode='json',exclude={'expected_revision'})
    expected['resource_limit']=f'{command.resource_limit:.3f}' if command.resource_limit is not None else None
    if 'calendar_resource' in command.model_fields_set:
        expected['calendar_resource']=command.calendar_resource.model_dump(mode='json') if command.calendar_resource else None
    if any(not expected.keys()<=row.keys() for row in (receipt,after)):
        return result('unverified','readback_fields_missing')
    checks=[all(row.get(key)==value for key,value in expected.items()) for row in (receipt,after)]
    if before:
        checks.extend(after.get(key)==before[key] for key in
            ('equipment_id','position_code','usage_unit','initial_usage','current_usage','readings') if key in before)
    return result('confirmed' if all(checks) else 'failed','postcondition_verified' if all(checks) else 'postcondition_mismatch',checks)


def _procurement_postcondition(arguments,receipt,before,after):
    from app.schemas.procurement import ProcurementLineCommand
    from app.integration.procurement_estimate import source_key
    def result(status,reason,checks=()):
        return _outcome(status,reason,before,receipt,after,checks)
    try:
        command=ProcurementLineCommand.model_validate(arguments['body'])
    except (ValidationError,KeyError,TypeError):
        return result('unverified','invalid_demand_command')
    path=arguments.get('path',{})
    sheet=after.get('sheet')
    rows=after.get('items')
    line=receipt.get('line')
    if not isinstance(sheet,dict) or not isinstance(line,dict) or not isinstance(rows,list) or not rows or not isinstance(rows[0],dict):
        return result('unverified','demand_readback_missing')
    current=rows[0]
    revision=command.expected_sheet_revision+1
    identity=_uuid(receipt.get('sheet_id'))
    if not identity or not _uuid(path.get('draft_id')) or any(row.get('draft_id')!=path['draft_id'] or
        row.get('plan_revision')!=path.get('plan_revision') for row in (sheet,receipt)):
        return result('unverified','demand_context_mismatch')
    if receipt.get('sheet_revision')!=revision or sheet.get('revision')!=revision:
        return result('unverified','demand_readback_revision_changed')
    expected=command.model_dump(mode='json',exclude={'expected_sheet_revision','idempotency_key'})
    expected.update(quantity=f'{command.quantity:.3f}',unit_price=f'{command.unit_price:.2f}' if command.unit_price is not None else None,
        source_key=source_key(command),sheet_id=identity,sheet_revision=revision)
    if after.get('source_key')!=expected['source_key'] or sheet.get('sheet_id')!=identity or after.get('offset')!=0:
        return result('unverified','demand_selector_mismatch')
    if any(not expected.keys()<=row.keys() for row in (line,current)):
        return result('unverified','demand_readback_fields_missing')
    checks=[all(row[key]==value for key,value in expected.items()) for row in (line,current)]
    checks.extend((line==current,bool(_uuid(line.get('line_version_id'))),_revision(line.get('line_revision')) is not None))
    return result('confirmed' if all(checks) else 'failed','postcondition_verified' if all(checks) else 'postcondition_mismatch',checks)


def _lifecycle_postcondition(tool_name,arguments,receipt,before,after):
    from app.schemas.registry import ComponentCreate,ComponentReplacement
    from app.integration.registry import _definition_snapshot
    def result(status,reason,checks=()):
        return _outcome(status,reason,before,receipt,after,checks)
    replacing=tool_name=='component_replace'
    try:
        command=(ComponentReplacement if replacing else ComponentCreate).model_validate(arguments['body'])
    except (ValidationError,KeyError,TypeError):
        return result('unverified','invalid_component_lifecycle_command')
    rows=after.get('items')
    if not isinstance(rows,list):return result('unverified','component_readback_missing')
    def current(row):
        matches=[item for item in rows if isinstance(item,dict) and item.get('component_id')==row.get('component_id')]
        return matches[0] if len(matches)==1 else None
    def stored_facts(row):
        # Estimates and their status follow the site-local clock without a DB
        # revision. Policy, instance, readings and links remain strict facts.
        return {key:value for key,value in row.items() if key not in ('normative_replacement','resource_state')}
    definition=command.replacement if replacing else command
    installed=receipt.get('installed') if replacing else receipt
    removed=receipt.get('removed') if replacing else None
    path=arguments.get('path',{})
    checks=[]
    if replacing:
        if not isinstance(removed,dict) or not _uuid(path.get('component_id')) or removed.get('component_id')!=path['component_id']:
            return result('unverified','removed_component_missing')
        fresh=current(removed)
        if not fresh or fresh.get('revision')!=command.expected_revision+1:
            return result('unverified','removed_component_revision_changed')
        expected=dict(component_id=path['component_id'],revision=command.expected_revision+1,
            removed_on=command.removed_on.isoformat(),removal_reason=command.reason)
        if any(not expected.keys()<=row.keys() for row in (removed,fresh)):
            return result('unverified','removed_component_fields_missing')
        checks.extend(all(row[k]==v for k,v in expected.items()) for row in (removed,fresh))
        checks.append(stored_facts(removed)==stored_facts(fresh))
        if definition is None:
            checks.extend((installed is None,removed.get('replaced_by_component_id') is None))
            return result('confirmed' if all(checks) else 'failed','postcondition_verified' if all(checks) else 'postcondition_mismatch',checks)
    if not isinstance(installed,dict) or not _uuid(installed.get('component_id')):
        return result('unverified','installed_component_missing')
    fresh=current(installed)
    if not fresh or fresh.get('revision')!=1:return result('unverified','installed_component_revision_changed')
    equipment=removed.get('equipment_id') if replacing else path.get('equipment_id')
    if not _uuid(equipment):return result('unverified','lifecycle_equipment_missing')
    expected=_definition_snapshot(definition)
    expected.update(component_id=installed['component_id'],equipment_id=equipment,revision=1,removed_on=None,
        initial_usage=f'{definition.initial_usage:.3f}',current_usage=f'{definition.initial_usage:.3f}',readings=[],
        resource_limit=f'{definition.resource_limit:.3f}' if definition.resource_limit is not None else None,
        calendar_resource=definition.calendar_resource.model_dump(mode='json') if definition.calendar_resource else None,
        replacement_source_component_id=removed['component_id'] if replacing else None)
    if any(not expected.keys()<=row.keys() for row in (installed,fresh)):
        return result('unverified','installed_component_fields_missing')
    checks.extend(all(row[k]==v for k,v in expected.items()) for row in (installed,fresh))
    checks.append(stored_facts(installed)==stored_facts(fresh))
    if replacing:
        checks.extend((removed.get('replaced_by_component_id')==installed['component_id'],
            removed['component_id']!=installed['component_id']))
        if command.work_order_id is not None:
            linked=dict(replacement_work_order_id=str(command.work_order_id),
                replacement_work_report_id=str(command.work_report_id),replacement_reason=command.reason)
            checks.extend(all(key in row and row[key]==value for key,value in linked.items()) for row in (removed,installed))
    return result('confirmed' if all(checks) else 'failed','postcondition_verified' if all(checks) else 'postcondition_mismatch',checks)


def _reminder_postcondition(tool_name,arguments,receipt,before,after):
    from app.schemas.reminders import ComponentReminderCommand, ProcurementReminderCommand
    def result(status,reason,checks=()):
        return _outcome(status,reason,before,receipt,after,checks)
    is_component=tool_name=='component_reminder_save'
    try:
        command=(ComponentReminderCommand if is_component else ProcurementReminderCommand).model_validate(arguments['body'])
    except (ValidationError,KeyError,TypeError):
        return result('unverified','invalid_reminder_command')
    saved,current=receipt.get('settings'),after.get('settings')
    if not isinstance(saved,dict) or not isinstance(current,dict):
        return result('unverified','reminder_readback_missing')
    expected=command.model_dump(mode='json',exclude={'expected_revision','idempotency_key'})
    expected.update(revision=command.expected_revision+1)
    if not _uuid(saved.get('site_id')) or saved.get('site_id')!=current.get('site_id'):
        return result('unverified','reminder_site_mismatch')
    if is_component:
        identity=arguments.get('path',{}).get('component_id')
        if not _uuid(identity):return result('unverified','reminder_component_missing')
        expected['component_id']=identity
    if any(not expected.keys()<=row.keys() for row in (saved,current)):
        return result('unverified','reminder_readback_fields_missing')
    if current.get('revision')!=expected['revision']:
        return result('unverified','reminder_readback_revision_changed')
    checks=[all(row[key]==value for key,value in expected.items()) for row in (saved,current)]
    return result('confirmed' if all(checks) else 'failed','postcondition_verified' if all(checks) else 'postcondition_mismatch',checks)


def _workspace_postcondition(tool_name, arguments, receipt, before, after):
    from app.schemas.planning_workspaces import WorkspaceCreate, WorkspaceUpdate
    creating = tool_name == 'planning_workspace_create'
    try:
        command = (WorkspaceCreate if creating else WorkspaceUpdate).model_validate(arguments['body'])
        fields = command.model_dump(mode='json')
        if not creating:
            fields = {key:value for key,value in fields.items() if key in command.model_fields_set}
    except (ValidationError, KeyError, TypeError):
        return _outcome('unverified', 'invalid_workspace_command', before, receipt, after)
    identity = _uuid(receipt.get('workspace_id'))
    revision = _revision(receipt.get('revision'))
    if not identity or not revision or after.get('workspace_id') != identity:
        return _outcome('unverified', 'workspace_receipt_mismatch', before, receipt, after)
    if after.get('revision') != revision:
        return _outcome('unverified', 'readback_revision_changed', before, receipt, after)
    wanted = {key:value for key,value in fields.items() if key not in ('request_id','expected_revision')}
    checks = [receipt.get('site_id') == after.get('site_id')]
    if creating:
        checks.extend((revision == 1,receipt.get('selected_plan') is None,after.get('selected_plan') is None,
                       receipt.get('published_count') == 0,after.get('published_count') == 0))
    else:
        if not before or before.get('revision') != command.expected_revision:
            return _outcome('unverified', 'before_revision_mismatch', before, receipt, after)
        changed = any(before.get(key) != value for key,value in wanted.items())
        def selected_identity(value):
            plan=value.get('selected_plan') or {}
            return (plan.get('draft_id'),plan.get('revision'))
        checks.extend((selected_identity(receipt)==selected_identity(before)==selected_identity(after),
                       receipt.get('published_count')==before.get('published_count')==after.get('published_count')))
        checks.extend((identity == arguments.get('path', {}).get('workspace_id') == before.get('workspace_id'),
                       revision == command.expected_revision + int(changed)))
        for key in ('title','intent','period','system_ids','source_refs'):
            if key not in wanted:
                checks.append(receipt.get(key) == before.get(key) == after.get(key))
    for key,value in wanted.items():
        checks.append(receipt.get(key) == value == after.get(key))
    result = _outcome('confirmed' if all(checks) else 'failed',
                      'workspace_saved' if all(checks) else 'postcondition_mismatch',
                      before, receipt, after, checks)
    if result['status'] == 'confirmed':
        result['summary'] = 'Подготовка сохранена. Нормативы, задания и календарь не изменены.'
    return result


def _workspace_selection_postcondition(arguments,receipt,before,after):
    def result(status,reason,checks=()):
        return _outcome(status,reason,before,receipt,after,checks)
    from app.schemas.planning_workspaces import WorkspaceSelectPlan
    try:
        command=WorkspaceSelectPlan.model_validate(arguments['body'])
    except (ValidationError,KeyError,TypeError):
        return result('unverified','invalid_workspace_selection')
    if not before or before.get('revision')!=command.expected_revision:
        return result('unverified','before_revision_mismatch')
    if receipt.get('revision')!=after.get('revision'):
        return result('unverified','readback_revision_changed')
    def selected(value):
        plan=value.get('selected_plan') or {}
        return (plan.get('draft_id'),plan.get('revision'))
    target=(str(command.draft_id),command.plan_revision)
    expected=command.expected_revision+int(selected(before)!=target)
    checks=[receipt.get('revision')==after.get('revision')==expected,
            receipt.get('workspace_id')==before.get('workspace_id')==after.get('workspace_id')==arguments.get('path',{}).get('workspace_id'),
            receipt.get('site_id')==before.get('site_id')==after.get('site_id'),
            selected(receipt)==target==selected(after),
            bool(before.get('selected_plan')) and before['selected_plan'].get('stale') is False,
            (receipt.get('selected_plan') or {}).get('stale') is False,
            (after.get('selected_plan') or {}).get('stale') is False]
    checks.extend(receipt.get(key)==before.get(key)==after.get(key) for key in
                  ('title','intent','period','system_ids','source_refs'))
    outcome=result('confirmed' if all(checks) else 'failed',
                   'workspace_plan_selected' if all(checks) else 'postcondition_mismatch',checks)
    if outcome['status']=='confirmed':
        outcome['summary']='Выбрана точная версия плана для подготовки. План и календарь не изменены.'
    return outcome


def verify_postcondition(tool_name, arguments, receipt, before=None, after=None):
    """Verify known operation semantics from validated server data, never text.

    A fresh authorized readback is required. A matching receipt alone does not
    prove the resource is still in that state. A newer read revision is reported
    as unverified, because a concurrent legitimate edit may explain it.
    """
    def result(status, reason, checks=()):
        return _outcome(status, reason, before, receipt, after, checks)
    if tool_name not in SUPPORTED:
        return result('unverified', 'unsupported_postcondition')
    receipt, after, before = _unwrap(receipt), _unwrap(after), _unwrap(before)
    if not isinstance(arguments, dict) or not isinstance(arguments.get('body'), dict):
        return result('unverified', 'invalid_command')
    if not receipt or not after:
        return result('unverified', 'readback_or_receipt_missing')
    if tool_name=='planning_workspace_select_plan':
        return _workspace_selection_postcondition(arguments,receipt,before,after)
    if tool_name in ('planning_workspace_create','planning_workspace_update'):
        return _workspace_postcondition(tool_name, arguments, receipt, before, after)
    if tool_name == 'staff_edit':
        return _staff_postcondition(arguments, receipt, before, after)
    if tool_name == 'component_edit':
        return _component_postcondition(arguments,receipt,before,after)
    if tool_name in ('component_install','component_replace'):
        return _lifecycle_postcondition(tool_name,arguments,receipt,before,after)
    if tool_name == 'procurement_line_save':
        return _procurement_postcondition(arguments,receipt,before,after)
    if tool_name in ('procurement_reminder_save','component_reminder_save'):
        return _reminder_postcondition(tool_name,arguments,receipt,before,after)
    if tool_name == 'portfolio_monthly_assembly':
        return _assembly_postcondition(arguments, receipt, after)
    body = arguments['body']
    if tool_name in ('started_instruction_propose', 'started_instruction_confirm'):
        proposing = tool_name == 'started_instruction_propose'
        identity = _uuid(receipt.get('proposal_id'))
        checks = [bool(identity), receipt == after.get('proposal'),
                  receipt.get('task_id') == arguments.get('path', {}).get('task_id'),
                  all(receipt.get(key) == (before or {}).get(key) for key in
                      ('expected_revision', 'execution_id', 'before', 'after', 'preview_digest')),
                  receipt.get('status') == ('pending' if proposing else 'confirmed')]
        if proposing:
            checks.append(receipt.get('reason') == body.get('reason'))
        else:
            revision = _revision(body.get('expected_revision'))
            checks.extend((receipt.get('proposal_id') == arguments.get('path', {}).get('proposal_id'),
                           revision is not None and receipt.get('revision') == revision + 1,
                           (after.get('instructions') or {}).get('items') == receipt.get('after')))
        return result('confirmed' if all(checks) else 'failed',
                      'postcondition_verified' if all(checks) else 'postcondition_mismatch', checks)
    if tool_name == 'task_instruction_change_confirm':
        previous = _revision(before.get('expected_revision')) if before else None
        identity = arguments.get('path', {}).get('task_id')
        if previous is None or not _uuid(identity):
            return result('unverified', 'expected_revision_missing')
        checks = [receipt.get('task_id') == identity == before.get('task_id'),
                  receipt.get('revision') == previous + 1,
                  receipt.get('items') == before.get('after') == after.get('items'),
                  after.get('scope') == 'frozen']
        outcome = result('confirmed' if all(checks) else 'failed',
                         'postcondition_verified' if all(checks) else 'postcondition_mismatch', checks)
        if outcome['status'] == 'confirmed':
            outcome['summary'] = 'Новые редакции закреплены за нарядом. Исполнителям отправлено уведомление.'
        return outcome
    if tool_name == 'instruction_generate':
        identity = _uuid(receipt.get('document_id'))
        checks = [bool(identity), _uuid(after.get('document_id')) == identity]
        for value in (receipt, after):
            checks.extend((value.get('revision') == 1, value.get('status') == 'draft',
                           value.get('equipment_id') == body.get('equipment_id'),
                           value.get('operation_ids') == [body.get('operation_id')], bool(value.get('parts'))))
        outcome = result('confirmed' if all(checks) else 'failed',
                         'postcondition_verified' if all(checks) else 'postcondition_mismatch', checks)
        if outcome['status'] == 'confirmed':
            outcome['summary'] = 'Черновик сохранён и не опубликован. Откройте редакцию и проверьте содержание.'
        return outcome
    if tool_name == 'workbook_instruction_apply':
        if not before or _revision(before.get('expected_revision')) is None:
            return result('unverified', 'expected_revision_missing')
        revision = before['expected_revision'] + 1
        checks = [bool(_uuid(before.get('document_id'))), receipt.get('parts') == after.get('parts'),
                  receipt.get('title') == after.get('title')]
        for value in (receipt, after):
            checks.extend((value.get('document_id') == before['document_id'], value.get('revision') == revision,
                           value.get('status') == 'draft', value.get('equipment_id') == before.get('equipment_id'),
                           before.get('operation_id') in (value.get('operation_ids') or []), bool(value.get('parts'))))
        if title_change := before.get('changes', {}).get('title'):
            checks.append(after.get('title') == title_change['after'])
        outcome = result('confirmed' if all(checks) else 'failed',
                         'postcondition_verified' if all(checks) else 'postcondition_mismatch', checks)
        if outcome['status'] == 'confirmed':
            outcome['summary'] = 'Правка XLSX сохранена как черновик. Действующая инструкция не изменилась.'
        return outcome
    if tool_name == 'workbook_operation_apply':
        previous = _revision(before.get('rule_version')) if before else None
        identity = receipt.get('binding_id')
        if not previous or not _uuid(identity):
            return result('unverified', 'binding_receipt_missing')
        revision = _revision(receipt.get('rule_version'))
        checks = [identity != before.get('binding_id'), revision is not None and revision > previous]
        for value in (receipt, after):
            checks.extend((value.get('binding_id') == identity, value.get('rule_version') == revision,
                           value.get('operation_id') == before.get('operation_id'),
                           value.get('valid_from') == body.get('effective_from'),
                           value.get('enabled') is before.get('enabled'),
                           value.get('instructions') == before.get('instructions', {}).get('after')))
        outcome = result('confirmed' if all(checks) else 'failed',
                         'postcondition_verified' if all(checks) else 'postcondition_mismatch', checks)
        if outcome['status'] == 'confirmed':
            outcome['summary'] = 'Новая версия регламента сохранена. Выданные наряды не переписаны.'
        return outcome
    if tool_name == 'catalog_decision':
        from app.schemas.catalog_decisions import DecisionCommand

        try:
            expected = DecisionCommand.model_validate(body).model_dump(mode='json')
        except ValidationError:
            return result('unverified', 'invalid_command')
        revision = expected['expected_revision']
        row = arguments.get('path', {}).get('number')
        if type(row) is not int or row < 1:
            return result('unverified', 'invalid_command')
        if after.get('revision') != revision + 1:
            return result('unverified', 'readback_revision_changed')
        checks = [bool(before) and before.get('revision') == revision]
        for value in (receipt, after):
            checks.extend((value.get('row_number') == row, value.get('revision') == revision + 1,
                           value.get('confirmed') is expected['confirm'],
                           value.get('decision') == expected['decision'],
                           value.get('reason') == expected['reason']))
        return result('confirmed' if all(checks) else 'failed',
                      'postcondition_verified' if all(checks) else 'postcondition_mismatch', checks)
    equipment = tool_name in EQUIPMENT
    key = 'equipment_id' if equipment else 'task_id'
    identity = receipt.get(key) if equipment else receipt.get('task', {}).get('id') if isinstance(receipt.get('task'), dict) else None
    expected_id = arguments.get('path', {}).get(key) if isinstance(arguments.get('path', {}), dict) else None
    if tool_name == 'equipment_create':
        expected_id = identity
    if not _uuid(expected_id) or _uuid(identity) != _uuid(expected_id):
        return result('unverified', 'receipt_identity_missing_or_mismatched')
    latest = after if equipment else after.get('task')
    saved = receipt if equipment else receipt['task']
    old = before if equipment else before.get('task') if before else None
    if not isinstance(latest, dict) or _uuid(latest.get('equipment_id' if equipment else 'id')) != _uuid(expected_id):
        return result('unverified', 'readback_identity_missing_or_mismatched')
    expected_revision = 1 if tool_name == 'equipment_create' else (_revision(body.get('expected_revision')) or 0) + 1
    if expected_revision <= 1 and tool_name != 'equipment_create':
        return result('unverified', 'expected_revision_missing')
    if _revision(saved.get('revision')) != expected_revision:
        return result('unverified', 'receipt_revision_mismatch')
    if _revision(latest.get('revision')) != expected_revision:
        return result('unverified', 'readback_revision_changed')
    if old and _revision(old.get('revision')) != expected_revision - 1:
        return result('unverified', 'before_revision_mismatch')
    try:
        if tool_name == 'report_attach_and_submit':
            ids = receipt['attached_photo_ids']
            outcome = receipt['submission']
            state = {'submitted':'submitted', 'draft_incomplete':'in_progress'}[outcome]
            old_photos = {p['id'] for p in before['execution']['photos']}
            checks = [len(set(ids)) == len(body['photos']) == len(ids), not set(ids) & old_photos,
                      all(_uuid(identity) for identity in ids)]
            for value in (receipt, after):
                report = value['execution']
                photos = {p['id']: p for p in report['photos']}
                checks += [value['task']['state'] == state, report['id'] == body['execution_id'],
                           value['task']['activeExecutionId'] == report['id'],
                           set(photos) == old_photos | set(ids),
                           (_instant(report['submittedAt']) is not None) == (outcome == 'submitted')]
                for identity, binding in zip(ids, body['photos'], strict=True):
                    photo = photos.get(identity, {})
                    checks += [photo.get('phase') == binding['phase'],
                               photo.get('viewKey') == binding['view_key'],
                               photo.get('checklistItemId') == binding['checklist_item_id']]
        else:
            check = _equipment_checks if equipment else _task_checks
            checks = check(tool_name, body, before, receipt) + check(tool_name, body, before, after)
    except (ValueError, TypeError, KeyError, AttributeError):
        return result('unverified', 'unsupported_result_shape')
    if not checks or not all(checks):
        return result('failed', 'postcondition_mismatch', checks)
    verified = result('confirmed', 'postcondition_verified', checks)
    if tool_name == 'report_attach_and_submit':
        if receipt['submission'] == 'submitted':
            verified['summary'] = 'Фото прикреплены. Отчёт передан инженеру на проверку.'
        else:
            details = '; '.join(receipt.get('missing_materials', [])[:12]) or receipt.get('submission_block')
            verified['summary'] = ('Фото сохранены в черновике. Отчёт не отправлен: '
                                   + (details or 'комплект неполный.'))[:1800]
    return verified


async def verify_action(app, tool, arguments, receipt, headers, before=None):
    """Read only through the same scoped API transport as execution."""
    if tool.name not in SUPPORTED:
        return verify_postcondition(tool.name, arguments, receipt, before)
    from .tools import invoke, validate_arguments
    # The caller pins EXPECTED_PRINCIPAL; the downstream authenticated endpoint
    # rechecks it. A tool descriptor does not confer authorization.
    from .tools import TOOLS
    try:
        if tool.name=='training_plan_change':
            value=_unwrap(receipt) or {}
            read=next(item for item in TOOLS if item.name=="training_plan_read")
            params=dict(path=arguments["path"],query=dict(revision=arguments["body"]["expected_revision"]+1))
            saved=_unwrap(await invoke(app,read,params,headers)) or {}
            checks=[value.get(k)==saved.get(k) and k in saved for k in
                    ("revision","state","request_id","action","analysis_id","order_count")]
            checks.append(saved.get("request_id")==str(arguments["body"]["request_id"]))
            return _outcome("confirmed" if all(checks) else "unverified","training_plan_readback",
                            before,receipt,value,checks)
        if tool.name=='document_analysis_delete':
            value=_unwrap(receipt) or {}
            identity=_uuid(arguments.get('path',{}).get('analysis_id'))
            checks=[identity is not None,value.get('deleted') is True,
                    _uuid(value.get('analysis_id'))==identity,
                    (before or {}).get('analysis_id')==identity]
            if not all(checks):
                return _outcome('unverified','document_delete_receipt_missing',before,receipt,value,checks)
            read=next(item for item in TOOLS if item.name=='document_analysis_read')
            try:
                after=await invoke(app,read,validate_arguments(app,read,{'path':{'analysis_id':identity}}),headers)
            except HTTPException as error:
                if error.status_code!=404:
                    raise
                return _outcome('confirmed','document_removed',before,receipt,
                                {'analysis_id':identity,'deleted':True},checks+[True])
            return _outcome('unverified','document_still_readable',before,receipt,after,checks+[False])
        if tool.name=='document_clarification_resolve':
            value=_unwrap(receipt) or {}
            path=arguments.get('path',{})
            identity=path.get('clarification_id')
            body=arguments.get('body',{})
            analysis=_uuid(path.get('analysis_id'))
            revision=value.get('revision')
            action=body.get('action')
            checks=[bool(identity),analysis is not None,value.get('clarification_id')==identity,
                    isinstance(revision,int) and not isinstance(revision,bool) and revision>=0]
            if not all(checks):
                return _outcome('unverified','document_clarification_receipt_missing',before,receipt,value,checks)
            from .tools import EXPECTED_PRINCIPAL
            principal=EXPECTED_PRINCIPAL.get()
            factory=getattr(getattr(app,'state',None),'factory',None)
            if not isinstance(principal,tuple) or len(principal)!=3 or factory is None:
                return _outcome('unverified','document_clarification_readback_unavailable',before,receipt,value,checks+[False])
            site=principal[1]
            with factory() as session:
                if action in ('confirm','defer'):
                    expected='confirmed' if action=='confirm' else 'deferred'
                    event=session.execute(text("""SELECT scope_key,revision,action FROM document_clarification_events
                        WHERE site_id=:site AND analysis_id=:analysis AND clarification_id=:clarification
                          AND revision=:revision AND action=:action LIMIT 1"""),
                        dict(site=site,analysis=analysis,clarification=identity,revision=revision,action=action)
                        ).mappings().first()
                    stored=None
                    if event and event['scope_key']:
                        stored=session.scalar(text("""SELECT 1 FROM document_clarifications
                            WHERE site_id=:site AND analysis_id=:analysis AND clarification_id=:clarification
                              AND scope_key=:scope AND revision=:revision AND status=:status LIMIT 1"""),
                            dict(site=site,analysis=analysis,clarification=identity,
                                 scope=event['scope_key'],revision=revision,status=expected))
                    checks.extend((value.get('status')==expected,event is not None,
                        bool(event and event['scope_key']),
                        bool(event and event['action']==action),
                        bool(event and event['revision']==revision),
                        stored is not None))
                else:
                    event=session.execute(text("""SELECT scope_key,revision,action FROM document_clarification_events
                        WHERE site_id=:site AND analysis_id=:analysis AND clarification_id=:clarification
                          AND revision=:revision AND action='reset' LIMIT 1"""),
                        dict(site=site,analysis=analysis,clarification=identity,revision=revision)
                        ).mappings().first()
                    leftover=session.scalar(text("""SELECT 1 FROM document_clarifications
                        WHERE site_id=:site AND analysis_id=:analysis AND clarification_id=:clarification
                          AND revision<=:revision LIMIT 1"""),
                        dict(site=site,analysis=analysis,clarification=identity,revision=revision))
                    checks.extend((value.get('state')=='open',event is not None,
                        bool(event and event['action']=='reset'),
                        bool(event and event['scope_key']=='all'),
                        leftover is None))
            return _outcome('confirmed' if all(checks) else 'unverified','document_clarification_readback',
                            before,receipt,{'clarification_id':identity,'revision':revision},checks)
        if tool.name=='staff_create':
            value=_unwrap(receipt) or {}
            identity=_uuid(value.get('user_id'))
            body=arguments['body']
            if not identity:
                return _outcome('unverified','staff_create_receipt_missing',before,receipt,value,[False])
            read=next(item for item in TOOLS if item.name=='staff_read')
            after=await invoke(app,read,validate_arguments(app,read,{'path':{'user_id':identity}}),headers)
            checks=[_uuid(after.get('user_id'))==identity,
                    after.get('role')==body.get('role'),
                    after.get('full_name')==body.get('full_name'),
                    after.get('email')==str(body.get('email','')).lower(),
                    after.get('membership_is_active')==body.get('is_active',True),
                    after.get('account_is_active')==body.get('is_active',True),
                    _revision(after.get('membership_revision',after.get('revision')))==_revision(value.get('revision')),
                    _equal(after.get('employed_from'),body.get('employed_from'),'employed_from'),
                    _equal(after.get('employed_until'),body.get('employed_until'),'employed_until')]
            return _outcome('confirmed' if all(checks) else 'unverified','staff_create_readback',
                            before,receipt,{'user_id':identity},checks)
        if tool.name=='staff_account_edit':
            value=_unwrap(receipt) or {}
            identity=_uuid(arguments.get('path',{}).get('user_id'))
            body=arguments['body']
            if not identity or not isinstance(before,dict) or _uuid(before.get('user_id'))!=identity:
                return _outcome('unverified','staff_account_readback_missing',before,receipt,value,[False])
            read=next(item for item in TOOLS if item.name=='staff_read')
            after=await invoke(app,read,validate_arguments(app,read,{'path':{'user_id':identity}}),headers)
            checks=[_uuid(after.get('user_id'))==identity,
                    _revision(after.get('account_revision'))==_revision(value.get('revision')),
                    after.get('full_name')==body.get('full_name'),
                    after.get('email')==str(body.get('email','')).lower(),
                    after.get('account_is_active')==body.get('is_active'),
                    after.get('membership_revision',after.get('revision'))==before.get('membership_revision',before.get('revision')),
                    after.get('membership_is_active')==before.get('membership_is_active'),
                    after.get('role')==before.get('role')]
            return _outcome('confirmed' if all(checks) else 'unverified','staff_account_readback',
                            before,receipt,{'user_id':identity},checks)
        if tool.name=='staff_credentials_reset':
            value=_unwrap(receipt) or {}
            identity=_uuid(arguments.get('path',{}).get('user_id'))
            if not identity or not isinstance(before,dict) or _uuid(before.get('user_id'))!=identity:
                return _outcome('unverified','staff_credentials_readback_missing',before,receipt,value,[False])
            read=next(item for item in TOOLS if item.name=='staff_read')
            after=await invoke(app,read,validate_arguments(app,read,{'path':{'user_id':identity}}),headers)
            expected=_revision(body.get('expected_revision')) if isinstance(body:=arguments.get('body',{}),dict) else None
            checks=[_uuid(after.get('user_id'))==identity,
                    expected is not None and _revision(value.get('revision'))==expected+1,
                    _revision(after.get('account_revision'))==expected+1]
            return _outcome('confirmed' if all(checks) else 'unverified','staff_credentials_readback',
                            before,receipt,{'user_id':identity,'revision':value.get('revision')},checks)
        if tool.name=='application_decide':
            value=_unwrap(receipt) or {}
            body=arguments['body']
            read=next(item for item in TOOLS if item.name=='workforce_read')
            after=await invoke(app,read,validate_arguments(app,read,{}),headers)
            pending=next((row for row in after.get('applications',[]) if str(row.get('application_id'))==str(arguments.get('path',{}).get('application_id'))),None)
            checks=[pending is None,value.get('status')==body.get('decision')]
            if isinstance(before,dict):
                application=next((row for row in before.get('applications',[]) if str(row.get('application_id'))==str(arguments.get('path',{}).get('application_id'))),None)
                checks.append(application is not None and _revision(application.get('revision'))==_revision(body.get('expected_revision')))
                if application and body.get('decision')=='accepted':
                    member=next((row for row in after.get('staff',[]) if str(row.get('user_id'))==str(application.get('user_id'))),None)
                    checks.extend((member is not None, bool(member and member.get('role')==body.get('role')),
                                   bool(member and member.get('membership_is_active')==body.get('is_active',True))))
                elif application and body.get('decision')=='rejected':
                    checks.append(next((row for row in after.get('staff',[]) if str(row.get('user_id'))==str(application.get('user_id'))),None) is None)
            return _outcome('confirmed' if all(checks) else 'unverified','application_readback',
                            before,receipt,{'status':value.get('status')},checks)
        if tool.name=='document_candidate_confirm':
            value=_unwrap(receipt) or {}
            identity=_uuid(value.get('decision_id'))
            if not identity:
                return _outcome('unverified','document_decision_missing',before,receipt,None)
            read=next(item for item in TOOLS if item.name=='document_decision_read')
            after=await invoke(app,read,validate_arguments(app,read,{'path':{
                'analysis_id':arguments['path']['analysis_id'],'decision_id':identity}}),headers)
            body=arguments['body']
            checks=(str(after.get('decision_id'))==identity,
                    str(after.get('analysis_id'))==arguments['path']['analysis_id'],
                    after.get('block_id')==arguments['path']['block_id'],
                    str(after.get('equipment_id'))==body['equipment_id'],
                    after.get('equipment_revision')==body['equipment_revision'],
                    after.get('preview_sha256')==body['preview_sha256'])
            return _outcome('confirmed' if all(checks) else 'unverified','document_decision_readback',before,receipt,
                            {'decision_id':identity},checks)
        if tool.name in ('document_analysis_create','document_analysis_existing','document_analysis_cancel','document_analysis_retry','document_analysis_undo'):
            value = _unwrap(receipt) or {}
            entries = value.get('items') if tool.name == 'document_analysis_create' else [value]
            if not isinstance(entries,list) or not entries or len(entries)>10:
                return _outcome('unverified','document_receipt_missing',before,receipt,None)
            read = next(item for item in TOOLS if item.name == 'document_analysis_read')
            checks=[]
            for entry in entries:
                identity = _uuid(entry.get('analysis_id')) if isinstance(entry,dict) else None
                if not identity:
                    return _outcome('unverified','document_receipt_missing',before,receipt,None)
                after = await invoke(app,read,validate_arguments(app,read,{'path':{'analysis_id':identity}}),headers)
                checks.extend((after.get('analysis_id')==identity,after.get('book_id')==entry.get('book_id'),
                               after.get('version')==entry.get('version'),
                               after.get('source_sha256')==entry.get('source_sha256'),
                               isinstance(after.get('revision'),int) and after['revision']>=entry.get('revision',0)))
                if tool.name=='document_analysis_cancel':
                    checks.append(after.get('state')=='cancelled')
                if tool.name=='document_analysis_undo':
                    checks.append(after.get('manifest',{}).get('undone') is True)
            return _outcome('confirmed' if all(checks) else 'unverified','document_readback',before,receipt,
                            {'count':len(entries)},checks)
        if tool.name in ('planning_workspace_create','planning_workspace_update','planning_workspace_select_plan'):
            value = _unwrap(receipt) or {}
            identity = _uuid(value.get('workspace_id'))
            if not identity:
                return _outcome('unverified', 'workspace_receipt_missing', before, receipt, None)
            read = next(item for item in TOOLS if item.name == 'planning_workspace_read')
            after = await invoke(app, read, validate_arguments(app, read, {
                'path': {'workspace_id': identity},
            }), headers)
            return verify_postcondition(tool.name, arguments, receipt, before, after)
        if tool.name in ('component_install','component_replace'):
            value=_unwrap(receipt) or {}
            target=value.get('removed') if tool.name=='component_replace' else value
            equipment=target.get('equipment_id') if isinstance(target,dict) else None
            read=next(item for item in TOOLS if item.name=='components_read')
            rows=await invoke(app,read,validate_arguments(app,read,{'path':{'equipment_id':equipment}}),headers)
            return verify_postcondition(tool.name,arguments,receipt,before,{'items':rows})
        if tool.name in ('procurement_reminder_save','component_reminder_save'):
            read=next(item for item in TOOLS if item.name==tool.name.replace('_save','_read'))
            after=await invoke(app,read,validate_arguments(app,read,{'path':arguments.get('path',{})}),headers)
            return verify_postcondition(tool.name,arguments,receipt,before,after)
        if tool.name == 'procurement_line_save':
            value=_unwrap(receipt) or {}
            read=next(item for item in TOOLS if item.name=='procurement_history')
            after=await invoke(app,read,validate_arguments(app,read,{
                'path':arguments['path'],'query':{'source_key':value['line']['source_key'],'offset':0,'limit':1},
            }),headers)
            return verify_postcondition(tool.name,arguments,receipt,before,after)
        if tool.name == 'portfolio_monthly_assembly':
            value = _unwrap(receipt) or {}
            identity = _uuid(value.get('draft_id'))
            if not identity:
                return _outcome('unverified', 'missing_assembly_receipt', before, receipt, None)
            read = next(item for item in TOOLS if item.name == 'draft_read')
            after = await invoke(app, read, validate_arguments(app, read, {
                'path': {'identity': identity}, 'query': {'revision': 1},
            }), headers)
            return verify_postcondition(tool.name, arguments, receipt, before, after)
        if tool.name == 'workbook_norm_decide':
            value = _unwrap(receipt) or {}
            body = arguments['body']
            revision = body['expected_revision']+1
            read = next(item for item in TOOLS if item.name == 'workbook_norm_review')
            after = await invoke(app, read, validate_arguments(app, read, {
                'path': arguments['path'], 'query': {**{k:arguments['query'][k] for k in ('sheet','link_revision')},
                                                     'recorded_revision':revision},
            }), headers)
            checks = (value.get('revision') == revision,
                      value.get('action') == body['action'], value.get('affects_normative') is False,
                      after.get('recorded_decision') == value)
            return _outcome('confirmed' if all(checks) else 'failed', 'norm_review_readback', before, receipt,
                            {'revision': after.get('decision_revision')}, checks)
        if tool.name == 'workbook_row_links_save':
            from app.schemas.workbook_preparation import SourceRowLinksSave
            command = SourceRowLinksSave.model_validate(arguments['body']).model_dump(mode='json')
            value = _unwrap(receipt) or {}
            revision = command['expected_revision']+1
            if value.get('revision') != revision or value.get('applied') is not False:
                return _outcome('unverified', 'row_links_receipt_mismatch', before, receipt, None)
            read = next(item for item in TOOLS if item.name == 'workbook_row_links')
            after = []
            offset = 0
            for _ in range(12):
                page = await invoke(app, read, validate_arguments(app, read, {
                    'path': arguments['path'], 'query': {'sheet': command['sheet'], 'recorded_revision': revision,
                                                       'offset': offset, 'limit': 100},
                }), headers)
                after.extend(page['items'])
                offset = page['next_offset']
                if offset is None:
                    break
            keys = ('row','header_row','address','target','supersedes_revision')
            expected = [{k: row[k] for k in keys} for row in sorted(command['rows'], key=lambda row: row['row'])]
            actual = [{k: row[k] for k in keys} for row in after]
            checks = (offset is None, expected == actual, after == value.get('links'),
                      all(row['source_sha256'] == command['source_sha256'] and row['checked_on'] == command['checked_on']
                          and row['reason'] == command['reason'] for row in after))
            return _outcome('confirmed' if all(checks) else 'failed', 'row_links_readback', before, receipt,
                            {'revision': revision}, checks)
        if tool.name == 'workbook_delete':
            book_id = arguments['path']['book_id']
            version = arguments['query']['expected_version']
            if not before or str(before['book_id']) != str(book_id) or before['version'] != version:
                return _outcome('unverified', 'workbook_snapshot_mismatch', before, receipt, None)
            read = next(item for item in TOOLS if item.name == 'workbook_version')
            try:
                after = await invoke(app, read, validate_arguments(app, read,
                    {'path': {'book_id': book_id, 'version': version}}), headers)
            except HTTPException as error:
                if error.status_code != 404:
                    raise
                return _outcome('confirmed', 'workbook_removed', before, receipt,
                                {'book_id': book_id, 'version': version, 'deleted': True})
            return _outcome('unverified', 'workbook_still_readable', before, receipt, after)
        if tool.name in ('started_instruction_propose', 'started_instruction_confirm'):
            path = {'task_id': arguments['path']['task_id']}
            read = next(item for item in TOOLS if item.name == 'started_instruction_proposals')
            proposal_id = (_unwrap(receipt) or {}).get('proposal_id')
            value = await invoke(app, read, validate_arguments(app, read, {
                'path': path, 'query': {'proposal_id': proposal_id},
            }), headers)
            after = {'proposal': next(iter(value['items']), None)}
            if tool.name == 'started_instruction_confirm':
                instructions = next(item for item in TOOLS if item.name == 'task_instructions')
                after['instructions'] = await invoke(app, instructions, validate_arguments(app, instructions, {'path': path}), headers)
            return verify_postcondition(tool.name, arguments, receipt, before, after)
        if tool.name in EQUIPMENT:
            value = _unwrap(receipt)
            identity = arguments.get('path', {}).get('equipment_id') if tool.name == 'equipment_edit' else value.get('equipment_id') if value else None
            name, path = 'equipment_read', {'equipment_id': identity}
        elif tool.name == 'component_edit':
            value=_unwrap(receipt)
            name,path='components_read',{'equipment_id':value.get('equipment_id') if value else None}
        elif tool.name == 'staff_edit':
            name, path = 'staff_read', arguments.get('path', {})
        elif tool.name == 'catalog_decision':
            name, path = 'catalog_decision_read', arguments.get('path', {})
        elif tool.name == 'instruction_generate':
            value = _unwrap(receipt)
            name, path = 'instruction_read', {'document_id': value.get('document_id') if value else None, 'revision': 1}
        elif tool.name == 'workbook_instruction_apply':
            name, path = 'instruction_read', {'document_id': before['document_id'], 'revision': before['expected_revision'] + 1}
        elif tool.name == 'workbook_operation_apply':
            name, path = 'regulations_read', {'equipment_id': before['equipment_id']}
        elif tool.name == 'task_instruction_change_confirm':
            name, path = 'task_instructions', arguments.get('path', {})
        else:
            name, path = 'task_read', arguments.get('path', {})
        read = next(item for item in TOOLS if item.name == name)
        after = await invoke(app, read, validate_arguments(app, read, {'path': path}), headers)
        if tool.name == 'workbook_operation_apply':
            value = _unwrap(receipt) or {}
            after = next((item for item in after if item['binding_id'] == value.get('binding_id')), None)
        elif tool.name == 'component_edit':
            rows=after if isinstance(after,list) else after.get('items',[]) if isinstance(after,dict) else []
            after=next((row for row in rows if row.get('component_id')==arguments.get('path',{}).get('component_id')),None)
    except Exception:
        # Never publish exception messages: backend failures may contain inputs.
        return _outcome('unverified', 'authorized_readback_failed', before, receipt, None)
    return verify_postcondition(tool.name, arguments, receipt, before, after)


def mark_interrupted_actions(session, *, conversation_id, cutoff):
    """CAS stale dispatch claims to uncertain; caller authorizes scope/commits.

    No mutation is dispatched or retried. A late original response can still
    replace this diagnostic state with its actual result.
    """
    if not _uuid(conversation_id) or not isinstance(cutoff, datetime) or cutoff.tzinfo is None:
        raise ValueError('An authorized conversation and timezone-aware cutoff are required')
    outcome = _outcome('unverified', 'dispatch_interrupted', None, None, None)
    result = session.execute(text("""UPDATE assistant_actions
        SET status='uncertain', finished_at=now(), result=CAST(:result AS jsonb)
        WHERE conversation_id=:conversation AND status='executing'
          AND started_at IS NOT NULL AND started_at<:cutoff"""),
        {'conversation': conversation_id, 'cutoff': cutoff,
         'result': json.dumps({'message': _SUMMARIES['unverified'], 'verification': outcome}, ensure_ascii=False)})
    return result.rowcount

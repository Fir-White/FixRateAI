"""Durable conversations and proposals. No model call owns a DB transaction."""
import asyncio,json,threading,logging,traceback,time,re
import os
from datetime import datetime,timedelta,timezone
from pathlib import Path
from uuid import UUID,uuid4
from fastapi import HTTPException
from sqlalchemy import text
from app.schemas.assistant import AgentStep,ToolSelection,FinalReply
from ml_service.app.providers.aitunnel import AITunnelClient,AITunnelConfig,AITunnelFailure
from ml_service.app.providers.ollama import OllamaClient,OllamaConfig,OllamaFailure
from .gigachat_provider import GigaChatAssistantClient,GigaChatConfig,GigaChatFailure
from .tools import available,catalog,describe,validate_arguments,invoke,preflight,fingerprint,bounded,EXPECTED_PRINCIPAL
from .attachments import SCOPE,COOKIE_EFFECTS,HUMAN_SECRET,owned,public as public_file,image_inputs
from .read_transport import read as read_tool,safe_arguments,result_summary

PROMPT_VERSION='fixrate-orchestrator-v1'
GRAPH_PROMPT_VERSION='fixrate-langgraph-v3'
DYNAMIC_PROMPT_VERSION='fixrate-llm-dynamic-v1'
OPERATOR_PROMPT_VERSION='fixrate-erp-operator-v1'


def prompt_version(settings):
    if settings.assistant_agent_version == 'v4':
        from .tool_agent import PROMPT_VERSION as version
        return version
    if settings.assistant_agent_version != 'v3':
        return PROMPT_VERSION
    return {'llm_dynamic': DYNAMIC_PROMPT_VERSION, 'erp_operator': OPERATOR_PROMPT_VERSION}.get(
        settings.assistant_v3_pipeline, GRAPH_PROMPT_VERSION)
PROMPTS=Path(__file__).parent/'prompts'
SLOTS=threading.BoundedSemaphore(2)
logger=logging.getLogger(__name__)
MAX_STEPS=12
MAX_TOOL_CALLS=20
PROVIDER_FAILURES=(AITunnelFailure,OllamaFailure,GigaChatFailure)

def now():return datetime.now(timezone.utc)
def dump(value):return json.dumps(value,ensure_ascii=False,default=str)

def progress_fact(tool,value):
    """Bounded, factual summary of a tool result; never expose arguments or reasoning."""
    if tool in ('tasks_find','staff_find','equipment_find','maintenance_catalog_read') and isinstance(value,dict):
        total=value.get('total');items=value.get('items')
        if isinstance(total,int) and not isinstance(total,bool) and total>=0 and isinstance(items,list):
            return {'total':total,'shown':len(items)}
    if tool in ('assignment_preview','assignment_prepare') and isinstance(value,dict):
        return {'ready':bool(value.get('command'))}
    return None

def selection_matches_title(choice,title):
    """Require the selected task's meaningful words to occur in the verified title."""
    ignored={'задание','работа','работу','задания','пожалуйста','выбираю','выберите','название'}
    words=[w for w in re.findall(r'[а-яa-z0-9]+',choice.casefold().replace('ё','е')) if len(w)>=4 and w not in ignored]
    title_words=re.findall(r'[а-яa-z0-9]+',title.casefold().replace('ё','е'))
    return bool(words) and all(any(t.startswith(w[:4]) for t in title_words) for w in words)

def person_mentioned(name,source):
    tokens=re.findall(r'[а-яa-z0-9]+',name.casefold().replace('ё','е'))
    wanted=[t for t in tokens if len(t)>=4 or t.isdigit()]
    actual=re.findall(r'[а-яa-z0-9]+',source.casefold().replace('ё','е'))
    return bool(wanted) and all(any(a==t if t.isdigit() else a.startswith(t[:4]) for a in actual) for t in wanted)

def matching_tasks(items,choice,request):
    tasks=[item for item in items if selection_matches_title(choice,item.get('summary',''))]
    if len(tasks)>1 and re.search(r'ближайш',request,re.I) and tasks[0].get('scheduledStart') and tasks[1].get('scheduledStart') and tasks[0]['scheduledStart']!=tasks[1]['scheduledStart']:
        return tasks[:1]
    return tasks

def task_choice_prompt(observations,force=False):
    """List only server-returned work; never ask the user to discover an internal ID."""
    failed=any(o.get('tool') in ('task_read','assignment_context','assignment_preview','task_assign') and o.get('status_code') in (404,422) for o in observations)
    result=next((o.get('result') for o in reversed(observations) if o.get('tool')=='tasks_find' and isinstance(o.get('result'),dict) and o['result'].get('items')),None)
    if not (failed or force) or not result:return None
    lines=[]
    for item in result['items'][:5]:
        if not isinstance(item,dict) or not re.fullmatch(r'[0-9a-fA-F-]{36}',str(item.get('id',''))):continue
        label=str(item.get('summary') or item.get('title') or 'Задание').replace('\n',' ')[:180]
        equipment=str(item.get('equipmentName') or 'оборудование не указано').replace('\n',' ')[:120]
        date=str(item.get('mandatoryDueDate') or item.get('scheduledStart') or 'дата не указана')[:10]
        overdue='; просрочено' if item.get('isOverdue') else ''
        states={'draft':'черновик','assigned':'назначено','in_progress':'в работе','submitted':'на проверке','rework_required':'на доработке','accepted':'завершено'}
        state=item.get('state');status=states.get(state,'статус не указан')
        lines.append(f"{len(lines)+1}. {label} — {equipment}, срок: {date}, статус: {status}{overdue} (ID: {item['id']})")
    if not lines:return None
    return 'Не удалось определить задание для назначения. Вот найденные работы:\n\n'+'\n'.join(lines)+'\n\nВыберите задание по номеру или ID. Если нужно другое, уточните название или дату.'

def chosen_task_id(choice,previous_answer):
    listed=re.findall(r'^\s*(\d+)\.\s.*\(ID: ([0-9a-fA-F-]{36})\)\s*$',previous_answer,re.M)
    value=choice.strip().casefold().rstrip('.! ')
    return next((identity for number,identity in listed if value in (number,identity.casefold())),None)

def needs_history(question,previous_answer=''):
    """Keep prior turns for explicit references and elliptical follow-up commands."""
    value=question.casefold().strip().replace('ё','е')
    selection=bool(previous_answer and len(value)<=200 and '?' not in value and re.search(r'(?:укажите|выберите|како[ей]|какую|уточните).{0,100}(?:задани|работ|сотрудник|исполнител)',previous_answer.casefold(),re.S))
    return bool(selection or re.search(r'\b(?:он|она|они|их|его|ее|ему|им|это|этот|эта|эту|эти|этого|этой|этом|этим|этому|ними|него|нее|них|там|тогда|тот|та|те|той|тех|также|еще|подробнее|продолжи\w*|предыдущ\w*|выше|указанн\w*|названн\w*|упомянут\w*)\b',value)
        or re.match(r'^а\s+',value)
        or re.fullmatch(r'(?:почему|зачем|как так|что дальше|и что)[\s?.!]*',value)
        or re.fullmatch(r'(?:да|нет|ага|угу|конечно|согласен|согласна|готов|готова|готовы|подтверждаю|верно|именно|хорошо|ладно|давай|делай)[\s?.!]*',value)
        or re.match(r'^(?:назначь|распредели|перенеси|отмени|выполни|подтверди|сравни|измени|удали|продолжай)(?:\s|$)',value))

def progress(app,turn_id,trace,tool=None):
    """Publish only server-controlled operation metadata, never model reasoning."""
    entries=[*trace,*([dict(tool=tool,status='running',at=now().isoformat())] if tool else [])]
    with app.state.factory() as session:
        session.execute(text("UPDATE assistant_turns SET trace=CAST(:trace AS jsonb) WHERE turn_id=:id AND status='running'"),dict(id=turn_id,trace=dump(entries)))
        session.commit()

def conversation(session,principal,identity,lock=False):
    row=session.execute(text('SELECT * FROM assistant_conversations WHERE conversation_id=:id AND site_id=:site AND user_id=:user AND role=:role'+(' FOR UPDATE' if lock else '')),
        dict(id=identity,site=principal.site_id,user=principal.user_id,role=principal.role)).mappings().first()
    if row is None:raise HTTPException(404,'Диалог не найден')
    return dict(row)

def action(session,principal,identity,lock=False):
    row=session.execute(text('''SELECT a.* FROM assistant_actions a JOIN assistant_conversations c USING(conversation_id)
        WHERE a.action_id=:id AND c.site_id=:site AND c.user_id=:user AND c.role=:role'''+(' FOR UPDATE OF a' if lock else '')),
        dict(id=identity,site=principal.site_id,user=principal.user_id,role=principal.role)).mappings().first()
    if row is None:raise HTTPException(404,'Предложение не найдено')
    return dict(row)

def public_action(row):
    from .tools import enrollment_values,mask_known_outputs
    known=enrollment_values(row['tool_name'],row.get('result'))|enrollment_values(row['tool_name'],row.get('before_snapshot'))
    result=dict(row)
    from .tools import TOOLS
    tool=next((t for t in TOOLS if t.name==row['tool_name']),None)
    result['secret_fields']=list(tool.secrets)+[k for k in tool.optional_secrets if row['arguments'].get('body',{}).get(k)==HUMAN_SECRET] if tool else []
    if row['tool_name'] in ('enrollment_read','enrollment_create'):
        from .tools import protected_result
        legacy=result.get('result')
        if legacy is not None:
            data=legacy.get('data') if isinstance(legacy,dict) and 'data' in legacy else legacy
            result['result']=dict(data=protected_result(row['tool_name'],data),verification=dict(
                status='unverified',reason='protected_output_requires_current_api_view',
                summary='Откройте защищённый просмотр с текущей проверкой прав.',evidence={}))
        if result.get('before_snapshot') is not None:
            safe=protected_result(row['tool_name'],result['before_snapshot'].get('preview'))
            result['before_snapshot']=dict(preview=safe,sha256=fingerprint(safe))

    # Crash after dispatch is deliberately not retried: the downstream API may have committed.
    if result['status']=='executing' and result['started_at'] and result['started_at']<now()-timedelta(minutes=3):
        result['status']='uncertain'
    return mask_known_outputs(result,known)

def audit(session,principal,identity,event,details):
    session.execute(text('''INSERT INTO audit_events(site_id,actor_type,actor_user_id,entity_type,entity_id,action,after_snapshot)
        VALUES (:site,'user',:user,'assistant_action',:id,:event,CAST(:details AS jsonb))'''),
        dict(site=principal.site_id,user=principal.user_id,id=identity,event=event,
             details=dump(dict(details,actor_role=principal.role))))

async def propose(app,session,principal,thread,tool,args,explanation,headers,turn_id=None,workflow_goal_id=None,workflow_root_turn_id=None):
    question=''
    legacy_turn=False
    if turn_id:
        if workflow_goal_id:
            workflow_root_turn_id=workflow_root_turn_id or turn_id
            root=session.scalar(text('SELECT turn_id FROM assistant_turns WHERE turn_id=:root AND conversation_id=:chat FOR UPDATE'),dict(root=workflow_root_turn_id,chat=thread['conversation_id']))
            if root is None:raise HTTPException(404,'Поручение не найдено')
        turn_source=session.execute(text('SELECT status,content,execution_engine FROM assistant_turns WHERE turn_id=:id FOR UPDATE'),dict(id=turn_id)).mappings().first()
        if turn_source is None or turn_source['status']!='running':raise HTTPException(409,'Ответ уже прерван. Отправьте новый запрос.')
        legacy_turn=turn_source['execution_engine'] in ('v2','v3')
        question=turn_source['content'] if legacy_turn else ''
        if workflow_root_turn_id:
            question=session.scalar(text('SELECT content FROM assistant_turns WHERE turn_id=:root AND conversation_id=:chat'),dict(root=workflow_root_turn_id,chat=thread['conversation_id'])) or question
        if workflow_goal_id:
            existing=session.scalar(text('SELECT action_id FROM assistant_actions WHERE workflow_root_turn_id=:root AND workflow_goal_id=:goal'),dict(root=workflow_root_turn_id,goal=workflow_goal_id))
            if existing:return public_action(action(session,principal,existing))
    if tool.name=='report_attach_and_submit' and (not turn_id or legacy_turn):
        raise HTTPException(403,'Подготовьте действие в диалоге v4.')
    args=validate_arguments(app,tool,args)
    if tool.name=='catalog_decision' and args['body'].get('confirm'):
        from app.security.permissions import permits
        if not permits(principal.role,'approve_exception'):
            raise HTTPException(403,'Подтверждение строки каталога требует отдельного согласования.')
    explicit=None
    if legacy_turn:
        from .explicit_draft import specification,arguments as explicit_arguments
        explicit=specification(question)
    if explicit and (tool.name!=explicit['tool'] or any(str(args.get('path',{}).get(key,'')).casefold()!=value.casefold() for key,value in explicit['path'].items())):
        raise HTTPException(422,'Операция или карточка не соответствует явной команде пользователя. Используйте указанные действие и идентификатор.')
    from .tools import file_fields
    for name in file_fields(app,tool):
        value=args.get('body',{}).get(name)
        if value:
            for identity in value if isinstance(value,list) else [value]:owned(app,identity)
    assignment_summary={} if tool.name=='task_assign' else None
    before=await preflight(app,tool,args,headers,assignment_summary=assignment_summary)
    if tool.name == 'workbook_delete':
        explanation = (f"Книга «{before['filename']}» и все её версии будут удалены без возможности восстановления. "
                       "Работы в календаре, наряды и перенесённые данные сохранятся.")
    if tool.name=='instruction_generate':
        model=before['model_selection']
        if args['body'].get('expected_model') not in (None,before['model_token']):
            raise HTTPException(409,'Выбор модели изменился. Подготовьте новую карточку.')
        args['body']['expected_model']=before['model_token']
        destination=('GigaChat' if model['provider']=='gigachat' else 'локальная Ollama' if model['provider']=='ollama' else 'облачный AI Tunnel') if model else None
        model_note=(f"Контекст будет передан в {destination}: {model['model']}.\n" if model else
                    'Нет выбранной модели. При изменении выбора потребуется новая карточка.\n')
        explanation=(f"Оборудование: {before['equipment_name']} ({before['equipment_code']}).\n"
                     f"Операция: {before['operation_title']} ({before['operation_code']}).\n"
                     + model_note +
                     "После подтверждения модель сохранит черновик. Для публикации проверьте его и отдельно утвердите редакцию.")
    if tool.name in ('document_analysis_create','document_analysis_existing','document_analysis_retry') and args.get('body',{}).get('external_consent') is True:
        explanation=("После подтверждения содержимое выбранных документов будет передано внешнему провайдеру GigaChat. "
                     "Может взиматься плата. Это разрешение относится только к данному запуску.")
    if tool.name=='workbook_instruction_apply':
        explanation=(f"Инструкция «{before['title']}», редакция {before['expected_revision']}.\n"
                     "Сверьте текст правки. Подтверждение сохранит только черновик, не изменяя действующую инструкцию.")
    if tool.name=='workbook_operation_apply':
        label='действующий регламент' if before['enabled'] else 'черновик регламента'
        explanation=(f"Операция «{before['title']}», версия {before['rule_version']}.\n"
                     f"Дата вступления в силу: {before['effective_from']}. Состояние: {label}.\n"
                     "Подтверждение сохранит новую версию. Уже выданные наряды и отчёты не переписываются.")
    if tool.name in ('task_instruction_change_confirm','started_instruction_propose','started_instruction_confirm'):
        previous, updated=({item['document_id']:item for item in before[key]} for key in ('before','after'))
        def label(item):
            return f"«{item['title']}», ред. {item['revision']}" if item else "нет"
        changes=[f"{label(previous.get(key))} → {label(updated.get(key))}"
                 for key in sorted(previous.keys()|updated.keys()) if previous.get(key)!=updated.get(key)]
        heading={
            'task_instruction_change_confirm':'Инструкции в назначенном наряде: было → станет. Назначенные исполнители получат уведомление.',
            'started_instruction_propose':'Отправить автору черновика предложение. Действующая инструкция не изменится.',
            'started_instruction_confirm':'Согласиться на замену инструкций текущей попытки. Чек-лист и отчёт сохранятся.',
        }[tool.name]
        explanation=heading+"\n"+"\n".join(changes)
    if tool.name in ('order_table_apply','workbook_order_apply'):
        explanation=('Отдельное подтверждение переноса назначенного наряда. Состав бригады не меняется; исполнители получат уведомление.'
                      if before['requires_assigned_confirmation'] else
                      'Проверьте перечисленные изменения и новые разовые наряды. До подтверждения данные нарядов не меняются.'
                      if tool.name=='order_table_apply' else
                      'Проверьте перечисленные изменения. До подтверждения данные нарядов не меняются.')
    if tool.name == 'workbook_cells_save' and args['body'].get('sync_schedule'):
        explanation = ('Подтверждение сохранит правки Excel без публикации.' if args['body'].get('publish_schedule') is False
                       else 'Подтверждение сохранит правки Excel и применит допустимые изменения к календарю. '
                            'Перенос назначенных работ требует отдельной сверки.')
    if legacy_turn and tool.name == 'equipment_edit':
        from .semantic_plan import QUOTED, UUID, asset_references, equipment_changes
        changes, incomplete = equipment_changes(question)
        business_fields = {key: value for key, value in args.get('body', {}).items() if key != 'expected_revision'}
        if incomplete or len(changes) > 1 and business_fields != changes:
            raise HTTPException(422, 'Карточка должна содержать все явно запрошенные изменения оборудования.')
        if len(changes) > 1 and isinstance(before, dict):
            if args.get('body', {}).get('expected_revision') != before.get('revision'):
                raise HTTPException(409, 'Ревизия оборудования изменилась. Откройте свежую карточку.')
            source = QUOTED.sub(' ', question)
            codes = {code.casefold() for code in asset_references(source)}
            ids = {value.lower() for value in re.findall(r'\b' + UUID + r'\b', source, re.I)}
            if ids:
                matches = ids == {str(before.get('equipment_id'))}
            elif codes:
                matches = codes == {str(before.get('asset_code')).casefold()}
            else:
                name = str(before.get('name') or '')
                matches = bool(name and re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', source, re.I))
            if not matches:
                raise HTTPException(422, 'Не удалось однозначно связать изменения с указанной карточкой оборудования.')
    if explicit:
        exact=explicit_arguments(explicit,before)
        if exact is None:raise HTTPException(422,'Явная команда не подтверждена текущим состоянием карточки')
        if set(args.get('body',{}))-set(exact['body']):raise HTTPException(422,'Для этой явной команды переданы непрошенные поля. Подготовьте только указанное изменение.')
        args=validate_arguments(app,tool,{**args,'body':exact['body']})
    if legacy_turn and tool.name in ('equipment_edit','staff_edit') and isinstance(before,dict):
        from .intents import literal_rename,explicit_revision,mutation_requested
        if mutation_requested(question):
            parts=re.split(r'\b(?:затем|после этого|then)\b',question,maxsplit=1,flags=re.I)
            source_action=parts[-1] if len(parts)==2 and not mutation_requested(parts[0]) else question
            body=dict(args.get('body',{}));revision=before.get('revision')
            # Supply the technical token while preparing the reviewable draft, not
            # during confirmation. Explicit user/MCP conditions remain authoritative.
            if type(revision) is int and revision>0 and not explicit_revision(source_action):body['expected_revision']=revision
            if tool.name=='equipment_edit' and 'name' in body:
                requested_name=literal_rename(source_action)
                if requested_name is not None:body['name']=requested_name
            args=validate_arguments(app,tool,{**args,'body':body})
    snapshot=None if before is None else dict(
         sha256=fingerprint(before),preview=before if tool.name in ('workbook_instruction_apply','workbook_operation_apply',
             'task_instruction_change_confirm','started_instruction_propose','started_instruction_confirm') else bounded(before))
    if assignment_summary:
        snapshot['assignment']=assignment_summary
    identity=uuid4();expires=now()+timedelta(minutes=15)
    sha=fingerprint(dict(tool=tool.name,arguments=args,before=snapshot,actor=str(principal.user_id),site=str(principal.site_id)))
    session.execute(text('''INSERT INTO assistant_actions(action_id,conversation_id,turn_id,tool_name,arguments,payload_sha256,before_snapshot,explanation,status,expires_at,workflow_goal_id,workflow_root_turn_id)
        VALUES (:id,:conversation,:turn,:tool,CAST(:args AS jsonb),:sha,CAST(:before AS jsonb),:explanation,'proposed',:expires,:goal,:root)'''),
        dict(id=identity,conversation=thread['conversation_id'],turn=turn_id,tool=tool.name,args=dump(args),sha=sha,before=dump(snapshot),explanation=explanation[:3000],expires=expires,goal=workflow_goal_id,root=workflow_root_turn_id))
    audit(session,principal,identity,'proposed',dict(tool=tool.name,payload_sha256=sha))
    if turn_id and turn_source['execution_engine'] == 'v3':
        from .graph_persistence import register_thread, thread_config
        config = thread_config(principal, thread['conversation_id'], 'action', identity)
        register_thread(session, config, thread['conversation_id'])
    session.commit()
    return public_action(action(session,principal,identity))

def provider_config(selection=None,site_id=None):
    from .model_preferences import config
    return config(selection,site_id)

def provider(selection=None,site_id=None):
    config=provider_config(selection,site_id)
    if isinstance(config,GigaChatConfig):
        return GigaChatAssistantClient(config)
    return OllamaClient(config) if isinstance(config,OllamaConfig) else AITunnelClient(config)

def turn_timeout_seconds(selection=None,site_id=None):
    try:
        config=provider_config(selection,site_id)
        return max(180,config.timeout+30)
    except ValueError:return 180

def configured(selection=None,site_id=None):
    try:
        config=provider_config(selection,site_id)
        if isinstance(config,GigaChatConfig):
            return dict(available=bool(config.credentials),model_ref=config.model_ref)
        return dict(available=True if isinstance(config,OllamaConfig) else bool(config.api_key),model_ref=config.model_ref)
    except ValueError:return dict(available=False,model_ref=None)

def prompt(agent):
    base=(PROMPTS/'assistant.md').read_text(encoding='utf-8')
    return base if agent=='assistant' else base+'\n\n'+(PROMPTS/(agent+'.md')).read_text(encoding='utf-8')

def compact(value,budget=18000):
    """Keep complete JSON; never slice a serialized tool response mid-value."""
    result=bounded(value)
    def shrink(item,limit,width):
        if isinstance(item,list):return [shrink(v,limit,width) for v in item[:limit]]
        if isinstance(item,dict):return {k:shrink(v,limit,width) for k,v in item.items()}
        if isinstance(item,str) and len(item)>width:return item[:width]+' [текст сокращён]'
        return item
    for limit,width in ((10,1500),(5,700),(2,300),(1,100)):
        if len(dump(result))<=budget:return result
        result=dict(data=shrink(bounded(value),limit,width),truncated=True,note='Ответ сокращён. Для точной операции прочитайте выбранную карточку или следующую страницу.')
    return result if len(dump(result))<=budget else dict(truncated=True,note='Слишком большой ответ. Уточните объект, фильтры или страницу.')

def readable_evidence(value, titles=None):
    """Project tool evidence for ordinary prose; tool execution keeps the original data."""
    names={'tool':'источник','source_arguments':'условия поиска','result':'результат','query':'параметры',
           'active_only':'только активные','period':'период','state':'состояние','dataOrigin':'происхождение данных',
           'status':'статус','assignees':'исполнители','start_at':'начало','end_at':'окончание'}
    labels={'synthetic_demo':'демонстрационные данные','draft':'черновик','assigned':'назначено',
            'accepted':'принято','completed':'выполнено','overdue':'просрочено','upcoming':'предстоящие',
            'unconfirmed':'не подтверждено','all':'все'}
    if titles is None:
        from .tools import TOOLS
        titles={tool.name:tool.title for tool in TOOLS}
    if isinstance(value,list):return [readable_evidence(item,titles) for item in value]
    if isinstance(value,dict):
        result={}
        for key,item in value.items():
            if isinstance(item,str) and re.fullmatch(r'[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}',item):continue
            if key=='tool' and isinstance(item,str):item=titles.get(item,item)
            elif key in ('status','state','period','dataOrigin') and isinstance(item,str):item=labels.get(item,item)
            result[names.get(key,key)]=readable_evidence(item,titles)
        return result
    return value

def incomplete_answer(question,trace,reason):
    if any(s['status']=='proposed' for s in trace):
        return 'Предложение подготовлено и доступно в карточке. Проверьте параметры и подтвердите изменение; оно пока не выполнено.'
    question=question.casefold()
    ranking=any(word in question for word in ('результатив','эффективн','лучш','рейтинг')) and any(word in question for word in ('работник','сотрудник','исполнител'))
    if ranking:
        return 'Пока не могу достоверно назвать самого результативного работника: сопоставимую статистику по сотрудникам подтвердить не удалось. Это не означает, что данных в системе нет. За какой период сравниваем и по какому критерию — принятым работам, трудозатратам или соблюдению сроков?'
    if reason in ('AITUNNEL_TIMEOUT','OLLAMA_TIMEOUT','GIGACHAT_TIMEOUT'):
        return 'Не удалось завершить проверку за отведённое время. По полученным сведениям надёжный ответ пока не подтверждён. Уточните объект или период, чтобы я проверил более узкий запрос.'
    if any(s.get('code')==403 for s in trace) and not any(s['status']=='completed' and s['tool']!='describe_tool' for s in trace):
        return 'Не удалось получить необходимые сведения: часть данных недоступна для вашей роли. Это не означает, что записей нет. Уточните доступный объект или обратитесь к пользователю с нужными правами.'
    return 'Мне пока не хватает проверенных сведений, чтобы уверенно ответить на этот вопрос. Проверку не удалось завершить, поэтому я не буду делать вывод по неполной выборке. Уточните нужный объект, период или критерий — продолжим с конкретными условиями.'

async def finish_answer(app,client,turn_id,question,history,observations,trace,reason,workbooks=None,images=None,server_context=None):
    progress(app,turn_id,trace,'__responding')
    if reason=='task_choice_needed' or re.search(r'назнач|распредел',question,re.I):
        choices=task_choice_prompt(observations,force=bool(re.search(r'ближайш',question,re.I)))
        if choices:return choices
    context=dict(question=question,history=[dict(user=t['content'][:3000],answer=t['answer'][:3000]) for t in reversed(history[1:4])] if needs_history(question,history[1]['answer'] if len(history)>1 else '') else [],
        verified_results=compact(observations,22000),completion_reason=reason,workbooks=workbooks or [],server_context=server_context or {})
    try:
        from .photo_reading import requested as reading_requested,VisiblePhotoReading,SYSTEM as reading_system,render as render_reading
        if len(images or [])==1 and reading_requested(question):
            value=await asyncio.to_thread(client.chat,[dict(role='system',content=reading_system),dict(role='user',content=question,images=images)],VisiblePhotoReading,1200)
            trace.append(dict(tool='__photo_observation',status='completed',result=dict(label_read=value.asset_label is not None,value_read=value.value is not None,unit_read=value.unit is not None)))
            return render_reading(value)
        simple=callable(getattr(client,'text',None)) and not observations and not workbooks and not images
        content=dict(question=question,history=context['history'],server_context=context['server_context']) if simple else context
        if not simple and callable(getattr(client,'text',None)) and not re.search(r'\b(?:uuid|json|api|идентификатор\w*|техническ\w*|поля|инструмент\w*)\b',question.casefold()):
            content={**context,'verified_results':readable_evidence(context['verified_results'])}
        messages=[dict(role='system',content=(PROMPTS/('conversation.md' if simple else 'final.md')).read_text(encoding='utf-8')),dict(role='user',content=dump(content))]
        if images:messages[-1]['images']=images
        if callable(getattr(client,'text',None)):
            return await asyncio.to_thread(client.text,messages,8192)
        result=await asyncio.to_thread(client.chat,messages,FinalReply,6000)
        return result.answer
    except Exception as exc:
        logger.warning('assistant_final_reply_unavailable turn=%s exception_type=%s',turn_id,type(exc).__name__)
        if isinstance(exc,PROVIDER_FAILURES):raise
        return incomplete_answer(question,trace,reason)

async def agent_turn(app,principal,thread_id,turn_id,headers):
    with app.state.factory() as session:
        engine = session.scalar(text('SELECT execution_engine FROM assistant_turns WHERE turn_id=:id'), dict(id=turn_id))
    if engine == 'v4':
        from .tool_agent import run
    elif engine == 'v3':
        from .graph_agent import run
    elif engine == 'v2':
        from .orchestrator import run
    else:
        raise RuntimeError('Unknown assistant execution engine')
    return await run(app,principal,thread_id,turn_id,headers)


def run_turn(app,principal,thread_id,turn_id,headers,credential=None,credential_source=None):
    from app import ai_settings
    try:
        with ai_settings.site_scope(principal.site_id, credential=credential, credential_source=credential_source):
            with app.state.factory() as session:
                claimed = session.execute(text("""UPDATE assistant_turns SET worker_claimed_at=now()
                    WHERE turn_id=:turn AND conversation_id=:chat AND status='running'
                      AND worker_claimed_at IS NULL AND (deadline_at IS NULL OR deadline_at>now())
                    RETURNING turn_id"""), dict(turn=turn_id, chat=thread_id)).scalar()
                session.commit()
            if claimed:
                asyncio.run(agent_turn(app,principal,thread_id,turn_id,headers))
    finally:
        SLOTS.release()


def expire_turns(session, conversation_id):
    """Expire a lost execution lease; recovery uses a fresh authorized message."""
    cutoff = now()
    expired = session.execute(text("""UPDATE assistant_turns
        SET status='failed', error_code='ASSISTANT_INTERRUPTED', finished_at=now(),
            answer=CASE WHEN workflow IS NOT NULL
                THEN 'Ответ прерван. Поручение сохранено, его можно продолжить.'
                ELSE 'Ответ прерван. Сообщение сохранено, его можно отправить повторно.' END
        WHERE conversation_id=:chat AND status='running'
          AND ((deadline_at IS NOT NULL AND deadline_at<=:now) OR
               (deadline_at IS NULL AND created_at<=:legacy_cutoff))
        RETURNING turn_id,execution_engine"""),
        dict(chat=conversation_id, now=cutoff,
             legacy_cutoff=cutoff-timedelta(seconds=turn_timeout_seconds()))).all()
    reject_turn_proposals(session, [row.turn_id for row in expired if row.execution_engine == 'v4'])
    return len(expired)


def reject_turn_proposals(session, turn_ids):
    if turn_ids:
        session.execute(text("""UPDATE assistant_actions SET status='rejected',finished_at=now()
            WHERE turn_id=ANY(CAST(:ids AS uuid[])) AND status='proposed'"""), dict(ids=turn_ids))

async def confirm(app,session,principal,row,headers,secret_values=None):
    EXPECTED_PRINCIPAL.set((principal.user_id,principal.site_id,principal.role))
    SCOPE.set((row['conversation_id'],principal.user_id,principal.site_id,principal.role))
    thread=conversation(session,principal,row['conversation_id'])
    tools=available(app,principal.role,'assistant');tool=tools.get(row['tool_name'])
    if tool is None or tool.mode!='write':raise HTTPException(403,'Право на действие изменилось')
    secret_values=secret_values or {}
    secret_fields=public_action(row)['secret_fields']
    if set(secret_values)!=set(secret_fields) or any(not isinstance(v,str) or not 1<=len(v)<=4096 for v in secret_values.values()):
        raise HTTPException(422,'Заполните защищённые поля подтверждения. Не отправляйте пароль сообщением.')
    arguments=row['arguments']
    if secret_fields:arguments={**arguments,'body':{**arguments.get('body',{}),**secret_values}}
    try:
        before=await preflight(app,tool,row['arguments'],headers)
        if row['before_snapshot'] is not None and fingerprint(before)!=row['before_snapshot']['sha256']:
            session.execute(text("UPDATE assistant_actions SET status='stale',finished_at=now() WHERE action_id=:id"),dict(id=row['action_id']))
            audit(session,principal,row['action_id'],'stale',dict(tool=tool.name));session.commit()
            raise HTTPException(409,'Данные изменились после подготовки. Попросите ИИ подготовить новое предложение.')
    except BaseException:
        session.rollback();raise
    session.execute(text("UPDATE assistant_actions SET status='executing',started_at=now() WHERE action_id=:id"),dict(id=row['action_id']))
    audit(session,principal,row['action_id'],'confirmed',dict(tool=tool.name,payload_sha256=row['payload_sha256']))
    # Claim before dispatch. Repeated confirmation will never dispatch this action twice.
    session.commit()
    try:
        from .attachments import CONFIRMED_REPORT
        confirmed=CONFIRMED_REPORT.set(tool.name=='report_attach_and_submit')
        try:
            value=await invoke(app,tool,arguments,headers)
        finally:
            CONFIRMED_REPORT.reset(confirmed)
        from .action_outcomes import verify_action
        verification=await verify_action(app,tool,arguments,value,headers,before=before)
        if tool.name=='profile_email' or (tool.name=='staff_edit' and str(arguments.get('path',{}).get('user_id'))==str(principal.user_id)):
            value=dict(data=value,navigate_to='/assistant')
        if tool.name in ('instruction_generate','workbook_instruction_apply'):
            value={key:value[key] for key in ('document_id','revision','title','equipment_id','operation_ids') if key in value}
            value['operation_id']=before['operation_id']
        if tool.name=='workbook_operation_apply':
            value=_workbook_operation_result(value,before)
        status='uncertain' if tool.name in ('document_analysis_create','document_analysis_existing','document_analysis_cancel','document_analysis_retry','document_analysis_undo','document_candidate_confirm','document_clarification_resolve','training_plan_change',
             'staff_create','staff_account_edit','staff_credentials_reset','application_decide',
             'catalog_decision','instruction_generate','workbook_instruction_apply',
            'workbook_operation_apply','task_instruction_change_confirm','started_instruction_propose',
             'started_instruction_confirm','workbook_delete','workbook_row_links_save','workbook_norm_decide','portfolio_monthly_assembly',
             'document_analysis_delete'
            ) and verification['status']!='confirmed' else 'succeeded'
        result=dict(data=bounded(value),verification=verification)
    except HTTPException as exc:
        status='uncertain' if exc.status_code>=500 or exc.status_code==413 else 'failed'
        result=dict(message=str(exc.detail)[:2000],status_code=exc.status_code)
    except BaseException:
        status='uncertain';result=dict(message='Результат выполнения не подтверждён. Проверьте карточку объекта перед новой командой.')
    updated=session.execute(text("""UPDATE assistant_actions SET status=:status,result=CAST(:result AS jsonb),finished_at=now()
        WHERE action_id=:id AND (status='executing' OR (status='uncertain' AND :status='failed'))"""),
        dict(id=row['action_id'],status=status,result=dump(result)))
    if updated.rowcount:
        audit(session,principal,row['action_id'],status,dict(tool=tool.name,payload_sha256=row['payload_sha256']))
    session.commit()
    return public_action(action(session,principal,row['action_id']))


def reconcile_instruction_generation(v,row,request):
    from app.integration.instruction_generator import generation_request_hash
    from app.integration.technical_instructions import MANAGE,_params,_read,document_key
    from app.schemas.technical_instructions import InstructionDetails,InstructionGenerate
    from app.security.permissions import permits
    from app.security.sessions import authenticate
    from .action_outcomes import verify_postcondition

    current=authenticate(request,v.session,lock=True)
    principal=v.principal
    if not permits(current.role,MANAGE) or (current.user_id,current.site_id,current.role)!=(
            principal.user_id,principal.site_id,principal.role):
        raise HTTPException(403,'Контекст доступа изменился')
    command=InstructionGenerate.model_validate(row['arguments']['body'])
    document=document_key(v,command.request_id)
    saved_hash=v.session.scalar(text("""
        SELECT request_hash FROM technical_instruction_revisions
        WHERE site_id=:site AND document_id=:document AND revision=1 AND created_by=:actor
        FOR SHARE
    """),_params(v,document,actor=principal.user_id))
    if saved_hash!=generation_request_hash(command):
        return public_action(row)
    value=_read(v,document,1)
    receipt=InstructionDetails.model_validate(value).model_dump(mode='json')
    verification=verify_postcondition(row['tool_name'],row['arguments'],receipt,after=receipt)
    if verification['status']!='confirmed':
        return public_action(row)
    data={key:receipt[key] for key in ('document_id','revision','title','equipment_id','operation_ids')}
    data['operation_id']=str(command.operation_id)
    return _complete_reconciliation(v,row,dict(data=data,verification=verification))


def _workbook_operation_result(receipt,before):
    return {key:receipt[key] for key in ('binding_id','rule_version','title','operation_id','valid_from')
            if key in receipt} | {'equipment_id':before['equipment_id']}


def reconcile_document_decision(v,row,request):
    from uuid import uuid5
    from app.integration.workbooks import require_editor
    from app.security.sessions import authenticate
    from app.integration.management import _edit
    from .action_outcomes import _outcome
    require_editor(v)
    with _edit(v,roles=("chief_engineer",),exact_roles=True,permission="edit_source_workbook",_owns_transaction=False):
        current=authenticate(request,v.session,lock=True)
    principal=v.principal
    if (current.user_id,current.site_id,current.role)!=(principal.user_id,principal.site_id,principal.role):
        raise HTTPException(403,'Контекст доступа изменился')
    if not v.session.scalar(text("SELECT is_active FROM sites WHERE site_id=:site FOR SHARE"),{"site":principal.site_id}):
        raise HTTPException(403,'Объект недоступен')
    args=row["arguments"]
    body=args["body"]
    receipt_id=uuid5(principal.site_id,f"document-link:{principal.user_id}:{UUID(body['request_id'])}")
    saved=v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site AND actor_user_id=:actor
        AND entity_type='document_decisions' AND entity_id=:id AND action='confirm'"""),
        dict(site=principal.site_id,actor=principal.user_id,id=receipt_id))
    intent=dict(analysis_id=args["path"]["analysis_id"],block_id=args["path"]["block_id"],
                **{key:value for key,value in body.items() if key!="request_id"})
    if not saved or saved.get("intent")!=intent:
        return public_action(row)
    receipt=saved["response"]
    decision=v.session.execute(text("""SELECT analysis_id,block_id,equipment_id,equipment_revision,preview_sha256
        FROM document_decisions WHERE site_id=:site AND decision_id=:id FOR SHARE"""),
        dict(site=principal.site_id,id=UUID(receipt["decision_id"]))).mappings().first()
    checks=(bool(decision),bool(decision and str(decision["analysis_id"])==intent["analysis_id"]),
            bool(decision and decision["block_id"]==intent["block_id"]),
            bool(decision and str(decision["equipment_id"])==body["equipment_id"]),
            bool(decision and decision["equipment_revision"]==body["equipment_revision"]),
            bool(decision and decision["preview_sha256"]==body["preview_sha256"]))
    if not all(checks):
        return public_action(row)
    verification=_outcome("confirmed","document_decision_receipt",None,receipt,{"count":1},checks)
    return _complete_reconciliation(v,row,dict(data=receipt,verification=verification))


def reconcile_document_action(v,row,request):
    from uuid import uuid5
    from hashlib import sha256
    from app.integration.workbooks import require_editor
    from app.security.sessions import authenticate
    from app.integration.management import _edit
    from .action_outcomes import _outcome

    require_editor(v)
    with _edit(v,roles=("chief_engineer",),exact_roles=True,permission="edit_source_workbook",_owns_transaction=False):
        current=authenticate(request,v.session,lock=True)
    principal=v.principal
    if (current.user_id,current.site_id,current.role)!=(principal.user_id,principal.site_id,principal.role):
        raise HTTPException(403,'Контекст доступа изменился')
    active=v.session.scalar(text("SELECT is_active FROM sites WHERE site_id=:site FOR SHARE"),dict(site=principal.site_id))
    if not active:
        raise HTTPException(403,'Объект недоступен')
    command=row['arguments']['body']
    name=row['tool_name']
    if name=="training_plan_change":
        from app.integration.training_plans import TrainingCommand,receipt
        cmd=TrainingCommand.model_validate(command)
        intent=dict(analysis_id=str(row["arguments"]["path"]["analysis_id"]),
                    **cmd.model_dump(mode="json",exclude_none=True))
        for required_key in ("action","expected_revision","request_id","job_id","day","time"):
            if required_key not in intent:
                intent[required_key]=getattr(cmd,required_key)
                if isinstance(intent[required_key],UUID):
                    intent[required_key]=str(intent[required_key])
        saved=v.session.scalar(text("""SELECT snapshot FROM training_plan_versions t
            JOIN workbook_analysis_runs r USING(site_id,analysis_id)
            WHERE site_id=:site AND actor_id=:actor AND request_id=:key AND intent=CAST(:intent AS jsonb)
            AND NOT (r.manifest ? 'undone')"""),dict(site=principal.site_id,actor=principal.user_id,
            key=cmd.request_id,intent=dump(intent)))
        if not saved:
            return public_action(row)
        value=receipt(saved)
        return _complete_reconciliation(v,row,dict(data=value,verification=_outcome(
            "confirmed","training_plan_readback",None,value,value,[True])))
    if name=="document_clarification_resolve":
        from app.integration.document_clarifications import ClarificationCommand
        cmd=ClarificationCommand.model_validate(command)
        path=row['arguments']['path']
        identity=uuid5(principal.site_id,f"document-clarification:{principal.user_id}:{cmd.request_id}")
        saved=v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site
            AND actor_user_id=:actor AND entity_type='document_clarifications' AND entity_id=:receipt
            AND action='clarify'"""),dict(site=principal.site_id,actor=principal.user_id,receipt=identity))
        intent=dict(analysis_id=str(UUID(path['analysis_id'])),clarification_id=path['clarification_id'],
                    **cmd.model_dump(mode='json'))
        if not saved or saved.get('intent')!=intent:
            return public_action(row)
        receipt=saved['response']
        if cmd.action=='reset':
            matched=bool(v.session.scalar(text("""SELECT 1 FROM document_clarification_events
                WHERE site_id=:site AND analysis_id=:id AND clarification_id=:clar
                  AND action='reset' AND revision=:rev LIMIT 1"""),
                dict(site=principal.site_id,id=UUID(path['analysis_id']),clar=path['clarification_id'],
                     rev=receipt.get('revision'))))
        else:
            matched=bool(v.session.scalar(text("""SELECT 1 FROM document_clarifications
                WHERE site_id=:site AND analysis_id=:id AND clarification_id=:clar
                  AND scope_key=:scope AND status=:status AND revision=:rev LIMIT 1"""),
                dict(site=principal.site_id,id=UUID(path['analysis_id']),clar=path['clarification_id'],
                     scope=receipt.get('scope_key'),status=receipt.get('status'),rev=receipt.get('revision'))))
        if not matched:
            return public_action(row)
        verification=_outcome('confirmed','document_clarification_receipt',None,receipt,
                              {'revision':receipt.get('revision')},[True])
        return _complete_reconciliation(v,row,dict(data=receipt,verification=verification))
    if name=="document_analysis_delete":
        path,body=row['arguments']['path'],row['arguments']['body']
        identity=uuid5(principal.site_id,f"document-permanent-delete:{principal.user_id}:{UUID(body['request_id'])}")
        saved=v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site
            AND actor_user_id=:actor AND entity_type='workbook_analysis_runs' AND entity_id=:receipt
            AND action='permanent_delete'"""),dict(site=principal.site_id,actor=principal.user_id,receipt=identity))
        intent=dict(analysis_id=str(UUID(path['analysis_id'])),expected_revision=body['expected_revision'],
                    acknowledge_permanent=True,delete_token=body.get('delete_token'))
        if not saved or saved.get('intent')!=intent:
            return public_action(row)
        receipt=saved['response']
        exists=v.session.scalar(text("""SELECT 1 FROM workbook_analysis_runs
            WHERE site_id=:site AND analysis_id=:id LIMIT 1"""),
            dict(site=principal.site_id,id=UUID(path['analysis_id'])))
        if exists:
            return public_action(row)
        verification=_outcome('confirmed','document_removed',None,receipt,
                              {'deleted':True,'analysis_id':receipt.get('analysis_id')},[True])
        return _complete_reconciliation(v,row,dict(data=receipt,verification=verification))
    action={'document_analysis_create':'register_batch','document_analysis_existing':'register_existing',
            'document_analysis_cancel':'cancel','document_analysis_retry':'retry','document_analysis_undo':'undo'}[name]
    prefix={'register_batch':'document-analysis','register_existing':'document-existing',
            'cancel':'document-cancel','retry':'document-retry','undo':'document-undo'}[action]
    identity=uuid5(principal.site_id,f"{prefix}:{principal.user_id}:{UUID(command['request_id'])}")
    saved=v.session.scalar(text("""SELECT after_snapshot FROM audit_events WHERE site_id=:site
        AND actor_user_id=:actor AND entity_type='workbook_analysis_runs' AND entity_id=:receipt AND action=:action"""),
        dict(site=principal.site_id,actor=principal.user_id,receipt=identity,action=action))
    if action == 'register_batch':
        expected=(row.get('before_snapshot') or {}).get('preview',{}).get('input_digest')
        matching=bool(saved and expected and saved.get('digest')==expected)
    elif action == 'register_existing':
        suffix=':external-consent' if command.get('external_consent') else ''
        expected=sha256(f"{command['book_id']}:{command['version']}:{command['source_sha256']}{suffix}".encode()).hexdigest()
        matching=bool(saved and saved.get('digest')==expected)
    else:
        intent=dict(analysis_id=str(UUID(row['arguments']['path']['analysis_id'])),expected_revision=command['expected_revision'])
        if action=='retry' and command.get('external_consent'):
            intent['external_consent']=True
        if action=='retry' and command.get('accept_duplicate_charge'):
            intent['accept_duplicate_charge']=True
        matching=bool(saved and saved.get('intent')==intent)
    if not matching:
        return public_action(row)
    receipt=saved['response']
    entries=receipt if action=='register_batch' else [receipt]
    checks=[]
    for entry in entries:
        result=v.session.execute(text("""SELECT analysis_id,book_id,version,source_sha256,state,revision,manifest
            FROM workbook_analysis_runs WHERE site_id=:site AND analysis_id=:id FOR SHARE"""),
            dict(site=principal.site_id,id=UUID(entry['analysis_id']))).mappings().first()
        checks.extend((bool(result),bool(result and str(result['book_id'])==entry['book_id']),
            bool(result and result['version']==entry['version'] and result['source_sha256']==entry['source_sha256']),
            bool(result and result['revision']>=entry['revision']),
            bool(result and (action!='cancel' or result['state']=='cancelled')),
            bool(result and (action!='undo' or result['manifest'].get('undone') is True))))
    if not all(checks):
        return public_action(row)
    value=dict(items=receipt) if action=='register_batch' else receipt
    verification=_outcome('confirmed','document_receipt_readback',None,value,{'count':len(entries)},checks)
    return _complete_reconciliation(v,row,dict(data=value,verification=verification))


def reconcile_management_action(v,row,request):
    from app.security.sessions import SITE_ACCESS_MANAGERS,authenticate
    from app.integration.management import _edit
    from .action_outcomes import _outcome

    principal=v.principal
    name=row['tool_name']
    arguments=row['arguments']
    path=arguments.get('path',{})
    body=arguments.get('body',{})
    workers=set()
    if name in ('staff_account_edit','staff_credentials_reset'):
        workers.add(UUID(path['user_id']))
    elif name=='application_decide':
        applicant=v.session.scalar(text("""SELECT user_id FROM employment_applications
            WHERE site_id=:site AND application_id=:id"""),
            dict(site=principal.site_id,id=UUID(path['application_id'])))
        if applicant is not None:
            workers.add(applicant)
    with _edit(v,workers=workers,roles=SITE_ACCESS_MANAGERS,permission='site_access',_owns_transaction=False):
        current=authenticate(request,v.session,lock=True)
    if (current.user_id,current.site_id,current.role)!=(principal.user_id,principal.site_id,principal.role):
        raise HTTPException(403,'Контекст доступа изменился')
    if not v.session.scalar(text("SELECT is_active FROM sites WHERE site_id=:site FOR SHARE"),
                            dict(site=principal.site_id)):
        raise HTTPException(403,'Объект недоступен')
    common=dict(site=principal.site_id,actor=principal.user_id,actor_role=principal.role)

    def finish(receipt,value,reason,checks):
        if not all(checks):
            return public_action(row)
        verification=_outcome('confirmed',reason,None,receipt,value,checks)
        return _complete_reconciliation(v,row,dict(data=receipt,verification=verification))

    if name=='staff_create':
        email=str(body.get('email','')).lower()
        active=bool(body.get('is_active',True))
        saved=v.session.execute(text("""SELECT entity_id,after_snapshot FROM audit_events
            WHERE site_id=:site AND actor_type='user' AND actor_user_id=:actor
              AND entity_type='site_memberships' AND action='create'
              AND after_snapshot->>'actor_role'=:actor_role
              AND after_snapshot->>'email'=:email AND after_snapshot->>'full_name'=:full_name
              AND after_snapshot->>'role'=:role AND (after_snapshot->>'is_active')::boolean=:active
            ORDER BY occurred_at DESC,audit_event_id DESC LIMIT 1"""),
            dict(common,email=email,full_name=body.get('full_name'),role=body.get('role'),active=active)
            ).mappings().first()
        if not saved:
            return public_action(row)
        identity=saved['entity_id']
        revision=(saved['after_snapshot'] or {}).get('revision')
        member=v.session.execute(text("""SELECT m.role,m.is_active AS membership_is_active,
              m.revision AS membership_revision,m.employed_from,m.employed_until,
              u.full_name,u.email,u.is_active AS account_is_active
            FROM site_memberships m JOIN users u USING(user_id)
            WHERE m.site_id=:site AND m.user_id=:id FOR SHARE OF m,u"""),
            dict(site=principal.site_id,id=identity)).mappings().first()
        date_text=lambda value: None if value is None else str(value)
        receipt=dict(user_id=str(identity),revision=revision)
        checks=[member is not None,
            bool(member and member['role']==body.get('role')),
            bool(member and member['full_name']==body.get('full_name')),
            bool(member and member['email']==email),
            bool(member and member['membership_is_active']==active),
            bool(member and member['account_is_active']==active),
            bool(member and member['membership_revision']==revision),
            bool(member and date_text(member['employed_from'])==body.get('employed_from')),
            bool(member and date_text(member['employed_until'])==body.get('employed_until'))]
        return finish(receipt,{'user_id':str(identity)},'staff_create_reconciled',checks)
    if name=='staff_account_edit':
        identity=UUID(path['user_id'])
        email=str(body.get('email','')).lower()
        active=bool(body.get('is_active'))
        expected=body.get('expected_revision')
        saved=v.session.execute(text("""SELECT after_snapshot FROM audit_events
            WHERE site_id=:site AND actor_type='user' AND actor_user_id=:actor
              AND entity_type='users' AND action='account_update' AND entity_id=:id
              AND after_snapshot->>'actor_role'=:actor_role
              AND after_snapshot->>'full_name'=:full_name AND after_snapshot->>'email'=:email
              AND (after_snapshot->>'is_active')::boolean=:active
              AND (after_snapshot->>'revision')::int=:revision
            ORDER BY occurred_at DESC,audit_event_id DESC LIMIT 1"""),
            dict(common,id=identity,full_name=body.get('full_name'),email=email,active=active,
                 revision=int(expected)+1)).mappings().first()
        if not saved:
            return public_action(row)
        receipt={key:saved['after_snapshot'].get(key) for key in ('revision','full_name','email','is_active')}
        account=v.session.execute(text("""SELECT u.full_name,u.email,u.is_active,u.revision
            FROM users u JOIN site_memberships m ON m.user_id=u.user_id AND m.site_id=:site
            WHERE u.user_id=:id FOR SHARE OF u,m"""),
            dict(site=principal.site_id,id=identity)).mappings().first()
        checks=[account is not None,
            bool(account and account['revision']==receipt['revision']==int(expected)+1),
            bool(account and account['full_name']==receipt['full_name']==body.get('full_name')),
            bool(account and account['email']==receipt['email']==email),
            bool(account and account['is_active']==receipt['is_active']==active)]
        return finish(receipt,{'user_id':str(identity)},'staff_account_reconciled',checks)
    if name=='staff_credentials_reset':
        identity=UUID(path['user_id'])
        expected=body.get('expected_revision')
        saved=v.session.execute(text("""SELECT after_snapshot FROM audit_events
            WHERE site_id=:site AND actor_type='user' AND actor_user_id=:actor
              AND entity_type='users' AND action='credentials_reset' AND entity_id=:id
              AND after_snapshot->>'actor_role'=:actor_role
              AND (after_snapshot->>'revision')::int=:revision
            ORDER BY occurred_at DESC,audit_event_id DESC LIMIT 1"""),
            dict(common,id=identity,revision=int(expected)+1)).mappings().first()
        if not saved:
            return public_action(row)
        revision=saved['after_snapshot'].get('revision')
        account=v.session.execute(text("""SELECT u.revision FROM users u
            JOIN site_memberships m ON m.user_id=u.user_id AND m.site_id=:site
            WHERE u.user_id=:id FOR SHARE OF u,m"""),
            dict(site=principal.site_id,id=identity)).mappings().first()
        receipt=dict(revision=revision)
        checks=[account is not None,
            bool(account and account['revision']==revision==int(expected)+1)]
        return finish(receipt,{'user_id':str(identity),'revision':revision},
                      'staff_credentials_reconciled',checks)
    if name=='application_decide':
        identity=UUID(path['application_id'])
        expected=body.get('expected_revision')
        decision=body.get('decision')
        saved=v.session.execute(text("""SELECT after_snapshot FROM audit_events
            WHERE site_id=:site AND actor_type='user' AND actor_user_id=:actor
              AND entity_type='employment_applications' AND action='decide' AND entity_id=:id
              AND after_snapshot->>'actor_role'=:actor_role
              AND after_snapshot->>'status'=:status
            ORDER BY occurred_at DESC,audit_event_id DESC LIMIT 1"""),
            dict(common,id=identity,status=decision)).mappings().first()
        if not saved:
            return public_action(row)
        expected_role=body.get('role') if decision=='accepted' else None
        application=v.session.execute(text("""SELECT user_id,status,revision FROM employment_applications
            WHERE site_id=:site AND application_id=:id FOR SHARE"""),
            dict(site=principal.site_id,id=identity)).mappings().first()
        member=v.session.execute(text("""SELECT role,is_active FROM site_memberships
            WHERE site_id=:site AND user_id=:user FOR SHARE"""),
            dict(site=principal.site_id,user=application['user_id'] if application else None)
            ).mappings().first() if application else None
        checks=[application is not None,
            bool(application and application['status']==decision),
            bool(application and application['revision']==int(expected)+1),
            (saved['after_snapshot'] or {}).get('role')==expected_role]
        if decision=='accepted':
            checks.extend([member is not None,
                bool(member and member['role']==expected_role),
                bool(member and member['is_active']==bool(body.get('is_active',True)))])
        else:
            checks.append(member is None)
        receipt=dict(status=decision)
        return finish(receipt,{'status':decision},'application_decision_reconciled',checks)
    return public_action(row)


def reconcile_workbook_operation(v,row,request):
    from fastapi.encoders import jsonable_encoder
    from app.integration.management import service_configurations
    from app.integration.workbook_operation_changes import OperationApply, read_receipt, receipt_hash, receipt_key
    from app.integration.workbooks import read_version, require_editor
    from app.security.permissions import permits
    from app.security.sessions import authenticate
    from .action_outcomes import verify_postcondition

    require_editor(v)
    current=authenticate(request,v.session,lock=True)
    principal=v.principal
    if not permits(current.role,'edit_source_workbook') or (current.user_id,current.site_id,current.role)!=(
            principal.user_id,principal.site_id,principal.role):
        raise HTTPException(403,'Контекст доступа изменился')
    arguments=row['arguments']
    before=row['before_snapshot']['preview']
    command=OperationApply.model_validate(arguments['body'])
    source=before['source']
    book=read_version(v,UUID(arguments['path']['book_id']),arguments['path']['version'])
    if str(book['book_id'])!=source['book_id'] or book['version']!=source['version'] or book['sha256']!=source['sha256']:
        return public_action(row)
    saved=read_receipt(v,receipt_key(v,command.request_id))
    if not saved or saved['request_hash']!=receipt_hash(source,command):
        return public_action(row)
    receipt=saved['response']
    after=next((item for item in service_configurations(v,UUID(before['equipment_id']))
                if str(item['binding_id'])==receipt['binding_id']),None)
    verification=verify_postcondition(row['tool_name'],arguments,receipt,before=before,after=jsonable_encoder(after))
    if verification['status']!='confirmed':
        return public_action(row)
    return _complete_reconciliation(v,row,dict(data=_workbook_operation_result(receipt,before),verification=verification))


def _complete_reconciliation(v,row,result):
    principal=v.principal
    v.session.execute(text("""UPDATE assistant_actions SET status='succeeded',result=CAST(:result AS jsonb),
        finished_at=now() WHERE action_id=:id AND status='uncertain'"""),
        dict(result=dump(result),id=row['action_id']))
    audit(v.session,principal,row['action_id'],'reconciled',dict(tool=row['tool_name'],payload_sha256=row['payload_sha256']))
    v.session.commit()
    return public_action(action(v.session,principal,row['action_id']))


def reject(session, principal, row):
    identity = row['action_id']
    if row['status'] == 'proposed':
        session.execute(text("UPDATE assistant_actions SET status='rejected',finished_at=now() WHERE action_id=:id"),
                        dict(id=identity))
        audit(session, principal, identity, 'rejected', dict(tool=row['tool_name']))
        session.commit()
    return public_action(action(session, principal, identity))


def action_uses_graph(session, row):
    return row['turn_id'] is not None and session.scalar(text(
        'SELECT execution_engine FROM assistant_turns WHERE turn_id=:id'
    ), dict(id=row['turn_id'])) == 'v3'

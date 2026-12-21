"""Private chat workspace, explicit confirmations, and stateless MCP tools transport."""
from datetime import timedelta
import json
from uuid import UUID,uuid4
from typing import Literal
from fastapi import BackgroundTasks,Depends,HTTPException,Query,Request,Response,UploadFile,File
from fastapi.responses import JSONResponse,FileResponse
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool
from app.schemas.assistant import ConversationCreate,ConversationUpdate,MessageCreate,ConfirmAction
from app.security.sessions import authenticate
from app.assistant import service as svc
from app.assistant.tools import available,catalog,describe,validate_arguments,invoke,bounded,EXPECTED_PRINCIPAL
from app.assistant.attachments import SCOPE,COOKIE_EFFECTS,MAX_FILE,public as public_file,content as file_content

BASE='/api/v1/assistant'
AGENTS=[dict(id='assistant',title='Ассистент',description='Оборудование, задания и повседневная работа'),
        dict(id='planner',title='Планирование',description='Версии плана, распределение и нагрузка'),
        dict(id='photo',title='Фотоанализ',description='Проверка сохранённых фотоотчётов')]

def forwarded(request):
    # Secrets remain only in memory and never enter prompts, DB records or tool results.
    return {key:request.headers[key] for key in ('cookie','x-csrf-token') if key in request.headers}

def recheck_chat_scope(request,v):
    current=authenticate(request,v.session,lock=True)
    expected=v.principal
    if (current.user_id,current.site_id,current.role)!=(expected.user_id,expected.site_id,expected.role):
        raise HTTPException(403,'Контекст доступа изменился')

def register_routes(app,views):
    from .assistant_workspace import register_routes as register_workspace
    register_workspace(app,views)
    from .assistant_models import register_routes as register_models
    from app.assistant import model_preferences
    register_models(app,views)
    @app.get(BASE+'/capabilities')
    def capabilities(response:Response,v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        preference=model_preferences.read(v.session,v.principal)
        version = svc.prompt_version(app.state.settings)
        return dict(**svc.configured(preference['selection'],v.principal.site_id),model_preference=preference,prompt_version=version,agents=AGENTS,
            tools={a['id']:catalog(app,v.principal.role,a['id']) for a in AGENTS})

    @app.get(BASE+'/conversations')
    def conversations(response:Response,offset:int=Query(0,ge=0),v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        params=dict(site=v.principal.site_id,user=v.principal.user_id,role=v.principal.role,offset=offset)
        rows=v.session.execute(text('''SELECT * FROM assistant_conversations WHERE site_id=:site AND user_id=:user AND role=:role
            ORDER BY pinned_at DESC NULLS LAST,updated_at DESC,conversation_id LIMIT 25 OFFSET :offset'''),params).mappings().all()
        count=v.session.scalar(text('SELECT count(*) FROM assistant_conversations WHERE site_id=:site AND user_id=:user AND role=:role'),params)
        return dict(items=[dict(r) for r in rows],total=count)

    @app.get(BASE+'/actions')
    def actions(response:Response,offset:int=Query(0,ge=0),v=Depends(views)):
        from app.assistant.action_history import history
        response.headers['Cache-Control']='private, no-store'
        return history(v.session,v.principal,offset)

    @app.post(BASE+'/conversations',status_code=201)
    def create(command:ConversationCreate,v=Depends(views)):
        identity=uuid4()
        if command.subject_task_id is not None:
            from app.security.permissions import has_role
            if app.state.settings.assistant_agent_version!='v4' or not has_role(
                    v.principal.role,('engineer','executor'),exact=True):
                raise HTTPException(403,'Привязка чата к наряду недоступна.')
            v.task(command.subject_task_id)
        v.session.execute(text('INSERT INTO assistant_conversations(conversation_id,site_id,user_id,role,title,agent,subject_task_id) VALUES (:id,:site,:user,:role,:title,:agent,:task)'),
            dict(id=identity,site=v.principal.site_id,user=v.principal.user_id,role=v.principal.role,title=command.title,agent=command.agent,task=command.subject_task_id))
        v.session.commit()
        return svc.conversation(v.session,v.principal,identity)

    @app.patch(BASE+'/conversations/{identity}')
    def update_conversation(identity:UUID,command:ConversationUpdate,request:Request,v=Depends(views)):
        recheck_chat_scope(request,v)
        row=v.session.execute(text('''UPDATE assistant_conversations
            SET title=coalesce(:title,title), title_manually_set=(:has_title OR title_manually_set),
                pinned_at=CASE WHEN :pinned IS TRUE THEN coalesce(pinned_at,now())
                               WHEN :pinned IS FALSE THEN NULL ELSE pinned_at END
            WHERE conversation_id=:id AND site_id=:site AND user_id=:user AND role=:role
            RETURNING *'''),dict(id=identity,site=v.principal.site_id,user=v.principal.user_id,role=v.principal.role,
                                 title=command.title,has_title=command.title is not None,pinned=command.pinned)).mappings().one_or_none()
        if row is None:
            raise HTTPException(404,'Диалог не найден')
        v.session.commit()
        return dict(row)

    @app.get(BASE+'/conversations/{identity}')
    def read(identity:UUID,response:Response,offset:int=Query(0,ge=0),v=Depends(views)):
        response.headers['Cache-Control']='private, no-store'
        thread=svc.conversation(v.session,v.principal,identity)
        from app.assistant.action_outcomes import mark_interrupted_actions
        mark_interrupted_actions(v.session,conversation_id=identity,cutoff=svc.now()-timedelta(minutes=3))
        # A lost process cannot leave the UI polling forever; read never retries model or action.
        svc.expire_turns(v.session, identity)
        turns=v.session.execute(text('SELECT * FROM assistant_turns WHERE conversation_id=:id ORDER BY created_at DESC,turn_id DESC LIMIT 25 OFFSET :offset'),dict(id=identity,offset=offset)).mappings().all()
        count=v.session.scalar(text('SELECT count(*) FROM assistant_turns WHERE conversation_id=:id'),dict(id=identity))
        rows=v.session.execute(text('''SELECT * FROM assistant_actions WHERE conversation_id=:id AND
            (turn_id=ANY(CAST(:turns AS uuid[])) OR turn_id IS NULL) ORDER BY created_at LIMIT 100'''),dict(id=identity,turns=[r['turn_id'] for r in turns])).mappings().all()
        from app.assistant import workflow as wf
        from app.assistant.tools import conversation_enrollment_values,workflow_enrollment_values,mask_known_outputs
        known=set(conversation_enrollment_values(v.session,v.principal,identity))
        for prior in turns:known.update(workflow_enrollment_values(prior['workflow']))
        turns=[mask_known_outputs(dict(prior,workflow=wf.sanitize_workflow(prior['workflow'])),known) for prior in turns]
        rows=[mask_known_outputs(svc.public_action(prior),known) for prior in rows]
        public_turns=[]
        workflow_roots=list({r['workflow']['root_turn_id'] for r in turns if r['workflow'] and r['workflow'].get('root_turn_id')})
        workflow_actions=v.session.execute(text('SELECT action_id,status,result,workflow_goal_id,workflow_root_turn_id,turn_id,expires_at,created_at FROM assistant_actions WHERE conversation_id=:chat AND workflow_root_turn_id=ANY(CAST(:roots AS uuid[]))'),dict(chat=identity,roots=workflow_roots)).mappings().all() if workflow_roots else []
        for row in turns:
            item=dict(row);state=item.get('workflow')
            item.pop('worker_claimed_at', None)
            item.pop('agent_context', None)
            if state:
                scoped_actions={str(a['action_id']):a for a in workflow_actions if str(a['workflow_root_turn_id'])==state.get('root_turn_id')}
                if state.get('task_execution'):
                    scoped_actions={key: a for key, a in scoped_actions.items()
                                    if a['turn_id']==row['turn_id'] or a['created_at']<=row['created_at']}
                wf.refresh_actions(v.session,state,scoped_actions)
                if item['status']=='failed':
                    for goal in state['goals']:
                        if goal['status'] in ('running','planned'):
                            goal.update(status='cancelled' if item['error_code']=='ASSISTANT_STOPPED' else 'blocked',reason=item['error_code'])
                    state['stop_reason']=item['error_code'];wf.update_outcome(state)
                if state.get('task_execution') and item['status']=='completed':
                    from app.assistant.task_execution import render
                    item['answer']=render(state)
                item['workflow']=wf.public_state(state)
            public_turns.append(item)
        v.session.commit()
        files=v.session.execute(text('''SELECT a.*,EXISTS(SELECT 1 FROM assistant_turn_attachments f WHERE f.attachment_id=a.attachment_id) AS sent
            FROM assistant_attachments a WHERE a.conversation_id=:id ORDER BY a.created_at DESC,a.attachment_id LIMIT 20'''),dict(id=identity)).mappings().all()
        linked=v.session.execute(text('''SELECT a.*,f.turn_id FROM assistant_turn_attachments f
            JOIN assistant_attachments a ON a.attachment_id=f.attachment_id AND a.conversation_id=f.conversation_id
            WHERE f.conversation_id=:id AND f.turn_id=ANY(CAST(:turns AS uuid[])) ORDER BY f.position'''),
            dict(id=identity,turns=[r['turn_id'] for r in turns])).mappings().all()
        by_turn={}
        for row in linked:by_turn.setdefault(row['turn_id'],[]).append(public_file(row))
        return dict(conversation=thread,turns=list(reversed([dict(r,attachments=by_turn.get(r['turn_id'],[])) for r in public_turns])),total=count,
            actions=[svc.public_action(r) for r in rows],attachments=[public_file(r) for r in files],pending_attachments=[public_file(r) for r in files if not r['sent']])

    @app.post(BASE+'/conversations/{identity}/turns/{turn_id}/stop')
    def stop_turn(identity:UUID,turn_id:UUID,v=Depends(views)):
        svc.conversation(v.session,v.principal,identity)
        row=v.session.execute(text("UPDATE assistant_turns SET status='failed',error_code='ASSISTANT_STOPPED',answer='Ответ остановлен по вашей просьбе.',finished_at=now() WHERE conversation_id=:id AND turn_id=:turn AND status='running' RETURNING turn_id"),dict(id=identity,turn=turn_id)).first()
        if row:
            v.session.execute(text("UPDATE assistant_actions SET status='rejected',finished_at=now() WHERE conversation_id=:id AND turn_id=:turn AND status='proposed'"),dict(id=identity,turn=turn_id))
            v.session.commit()
        elif not v.session.scalar(text('SELECT EXISTS(SELECT 1 FROM assistant_turns WHERE conversation_id=:id AND turn_id=:turn)'),dict(id=identity,turn=turn_id)):
            raise HTTPException(404,'Сообщение не найдено')
        return dict(stopped=bool(row))

    @app.delete(BASE+'/conversations/{identity}')
    def delete_conversation(identity:UUID,request:Request,v=Depends(views)):
        from app.storage import safe_storage_path
        recheck_chat_scope(request,v)
        svc.conversation(v.session,v.principal,identity)
        # Lock turns before the conversation, matching the proposal lock order.
        v.session.execute(text('SELECT turn_id FROM assistant_turns WHERE conversation_id=:id FOR UPDATE'),dict(id=identity)).all()
        svc.conversation(v.session,v.principal,identity,lock=True)
        actions=v.session.execute(text('SELECT status FROM assistant_actions WHERE conversation_id=:id FOR UPDATE'),dict(id=identity)).scalars().all()
        if 'executing' in actions:raise HTTPException(409,'Дождитесь завершения подтверждённого действия перед удалением чата')
        keys=list(v.session.scalars(text('SELECT storage_key FROM assistant_attachments WHERE conversation_id=:id'),dict(id=identity)))
        paths=[safe_storage_path(app.state.settings.photo_storage_root,key) for key in keys]
        for table in ('assistant_actions','assistant_turn_attachments','assistant_attachments','assistant_turns'):
            v.session.execute(text('DELETE FROM '+table+' WHERE conversation_id=:id'),dict(id=identity))
        v.session.execute(text('DELETE FROM assistant_conversations WHERE conversation_id=:id'),dict(id=identity))
        v.session.commit()
        for path in paths:
            try:path.unlink(missing_ok=True)
            except OSError:svc.logger.warning('assistant_attachment_cleanup_failed conversation=%s',identity)
        return dict(deleted=True)

    @app.post(BASE+'/conversations/{identity}/attachments',status_code=201)
    def upload(identity:UUID,file:UploadFile=File(...),v=Depends(views)):
        from pathlib import PureWindowsPath
        import hashlib
        from app.files import validate_upload
        from app.storage import safe_storage_path
        svc.conversation(v.session,v.principal,identity,lock=True)
        filename=PureWindowsPath(file.filename or 'file').name[:160]
        blob=file.file.read(MAX_FILE+1)
        if not blob or len(blob)>MAX_FILE:raise HTTPException(413,'Вложение должно быть от 1 байта до 10 МиБ')
        suffix=PureWindowsPath(filename).suffix.lower()
        if suffix=='.xlsx':
            if not blob.startswith(b'PK'):raise HTTPException(422,'Нужен настоящий файл Excel XLSX')
            mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        else:
            try:mime=validate_upload(blob,filename,file.content_type)
            except Exception:raise HTTPException(422,'Прикрепите XLSX или фотографию JPEG/PNG/WebP') from None
        sha=hashlib.sha256(blob).hexdigest()
        old=v.session.execute(text('SELECT * FROM assistant_attachments WHERE conversation_id=:id AND sha256=:sha AND original_name=:name'),dict(id=identity,sha=sha,name=filename)).mappings().first()
        if old:return public_file(old)
        count,total=v.session.execute(text('SELECT count(*),coalesce(sum(size_bytes),0) FROM assistant_attachments WHERE conversation_id=:id'),dict(id=identity)).one()
        if count>=20 or total+len(blob)>104857600:raise HTTPException(413,'В одном диалоге — до 20 вложений и 100 МиБ')
        file_id=uuid4();key=f'{v.principal.site_id}/assistant/{identity}/{file_id}'
        path=safe_storage_path(app.state.settings.photo_storage_root,key)
        try:
            path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(blob)
            v.session.execute(text('INSERT INTO assistant_attachments(attachment_id,conversation_id,original_name,mime_type,size_bytes,sha256,storage_key) VALUES (:id,:conversation,:name,:mime,:size,:sha,:key)'),dict(id=file_id,conversation=identity,name=filename,mime=mime,size=len(blob),sha=sha,key=key))
            v.session.commit()
        except BaseException:
            path.unlink(missing_ok=True);raise
        return public_file(v.session.execute(text('SELECT * FROM assistant_attachments WHERE attachment_id=:id'),dict(id=file_id)).mappings().one())

    @app.get(BASE+'/attachments/{identity}')
    def download(identity:UUID,v=Depends(views)):
        from app.storage import safe_storage_path
        row=v.session.execute(text('''SELECT a.* FROM assistant_attachments a JOIN assistant_conversations c USING(conversation_id)
            WHERE a.attachment_id=:id AND c.user_id=:user AND c.site_id=:site AND c.role=:role'''),dict(id=identity,user=v.principal.user_id,site=v.principal.site_id,role=v.principal.role)).mappings().first()
        if row is None:raise HTTPException(404,'Вложение не найдено')
        SCOPE.set((row['conversation_id'],v.principal.user_id,v.principal.site_id,v.principal.role))
        file_content(app,identity)
        return FileResponse(safe_storage_path(app.state.settings.photo_storage_root,row['storage_key']),filename=row['original_name'],media_type=row['mime_type'],headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})

    @app.get(BASE+'/conversations/{identity}/attachments/{attachment_id}/content')
    def attachment_read(identity:UUID,attachment_id:UUID,response:Response,sheet:str|None=Query(None,max_length=255),
                        offset:int=Query(0,ge=0),limit:int=Query(25,ge=1,le=25),q:str=Query('',max_length=200),full_book:bool=False,
                        coordinates_mode:Literal['sheets','structure','headers','row']|None=None,row:int|None=Query(None,ge=1,le=1048576),v=Depends(views)):
        from app.assistant.workbooks import coordinates, page
        svc.conversation(v.session,v.principal,identity)
        SCOPE.set((identity,v.principal.user_id,v.principal.site_id,v.principal.role))
        response.headers['Cache-Control']='private, no-store'
        if coordinates_mode:
            if full_book or offset or q or (coordinates_mode == 'row' and row is None):
                raise HTTPException(422, 'Для точного чтения укажите режим и номер строки, если нужен.')
            return coordinates(app, attachment_id, sheet, row, coordinates_mode)
        if full_book:
            from app.assistant.attachments import owned
            from app.assistant.workbooks import context
            row=owned(app,attachment_id)
            if row['mime_type']!='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet':raise HTTPException(422,'Полное чтение книги доступно только для XLSX')
            if sheet is not None or offset or q:raise HTTPException(422,'Для полного чтения книги не задавайте фильтр листа или страницы')
            book=context(app,[row])[0]
            return dict(workbook=book,attachment_id=str(attachment_id),complete=book.get('complete',False),source='private_attachment',status='blocked' if book.get('status')!='read' else 'complete' if book.get('complete') else 'partial')
        return page(app,attachment_id,sheet,offset,limit,q)

    @app.post(BASE+'/conversations/{identity}/messages',status_code=202)
    def message(identity:UUID,command:MessageCreate,background:BackgroundTasks,request:Request,v=Depends(views)):
        thread=svc.conversation(v.session,v.principal,identity,lock=True)
        svc.expire_turns(v.session, identity)
        message_content=command.content or 'Проанализируй прикреплённые файлы.'
        previous=v.session.execute(text('SELECT * FROM assistant_turns WHERE conversation_id=:id AND request_key=:key'),dict(id=identity,key=command.idempotency_key)).mappings().first()
        if previous:
            previous_files=list(v.session.scalars(text('SELECT attachment_id FROM assistant_turn_attachments WHERE turn_id=:id ORDER BY position'),dict(id=previous['turn_id'])))
            if previous['content']!=message_content or (command.attachment_ids is not None and previous_files!=command.attachment_ids):
                raise HTTPException(409,'Ключ повтора принадлежит другому сообщению или набору файлов')
            if command.model_preference_revision is not None and (previous['model_selection'] or {}).get('preference_revision')!=command.model_preference_revision:
                raise HTTPException(409,'Ключ повтора принадлежит сообщению с другим выбором модели')
            if previous['resume_turn_id']!=command.resume_turn_id:
                raise HTTPException(409,'Ключ повтора принадлежит продолжению другого поручения')
            return dict(turn_id=previous['turn_id'],status=previous['status'])
        resumed_workflow=None
        execution_engine=app.state.settings.assistant_agent_version
        version=svc.prompt_version(app.state.settings)
        if command.resume_turn_id is not None:
            if execution_engine=='v4':
                raise HTTPException(409,'Этот формат поручений больше не выполняется. Отправьте новое сообщение в текущем диалоге.')
            from app.assistant import workflow as wf
            source=v.session.execute(text('SELECT status,error_code,workflow,execution_engine,prompt_version FROM assistant_turns WHERE turn_id=:turn AND conversation_id=:chat'),dict(turn=command.resume_turn_id,chat=identity)).mappings().first()
            if not source or not source['workflow']:raise HTTPException(404,'Сохранённое поручение не найдено в этом диалоге')
            if source['status']=='running':raise HTTPException(409,'Поручение ещё выполняется')
            root=source['workflow'].get('root_turn_id')
            latest=v.session.execute(text("SELECT workflow FROM assistant_turns WHERE conversation_id=:chat AND workflow->>'root_turn_id'=:root ORDER BY created_at DESC,turn_id DESC LIMIT 1"),dict(chat=identity,root=root)).scalar()
            if latest:source=dict(source,workflow=latest)
            wf.refresh_actions(v.session,source['workflow'])
            execution_engine=source['execution_engine']
            version=source['prompt_version']
            unfinished_delivery=execution_engine=='v3' and source['error_code']=='ASSISTANT_INTERRUPTED'
            stopped=execution_engine=='v3' and source['error_code']=='ASSISTANT_STOPPED'
            if stopped or source['workflow']['outcome']=='cancelled' or source['workflow']['outcome']=='completed' and not unfinished_delivery:
                raise HTTPException(409,'Это поручение уже завершено или остановлено')
            resumed_workflow=wf.resume(source['workflow'])
        preference=model_preferences.read(v.session,v.principal)
        if command.model_preference_revision is not None and preference['revision']!=command.model_preference_revision:
            raise HTTPException(409,'Модель изменена в другом окне. Обновите выбор и повторите отправку.')
        selected_model=model_preferences.snapshot(preference)
        selected=command.attachment_ids
        if selected is None:
            selected=list(v.session.scalars(text('''SELECT a.attachment_id FROM assistant_attachments a WHERE a.conversation_id=:id
                AND NOT EXISTS(SELECT 1 FROM assistant_turn_attachments f WHERE f.attachment_id=a.attachment_id)
                ORDER BY a.created_at,a.attachment_id LIMIT 20'''),dict(id=identity)))
        files=v.session.execute(text('SELECT * FROM assistant_attachments WHERE conversation_id=:id AND attachment_id=ANY(CAST(:files AS uuid[]))'),
            dict(id=identity,files=selected)).mappings().all()
        if len(files)!=len(selected):raise HTTPException(404,'Вложение не найдено в этом диалоге')
        if sum(row['mime_type'].startswith('image/') for row in files)>4:raise HTTPException(422,'К одному сообщению можно отправить не больше четырёх изображений')
        if v.session.scalar(text("SELECT EXISTS(SELECT 1 FROM assistant_turns WHERE conversation_id=:id AND status='running')"),dict(id=identity)):
            raise HTTPException(409,'Дождитесь ответа на предыдущее сообщение')
        if not svc.configured(preference['selection'],v.principal.site_id)['available'] and not hasattr(app.state,'assistant_provider_factory'):raise HTTPException(503,'ИИ не настроен. Проверьте провайдер и модель чата на сервере.')
        if not svc.SLOTS.acquire(blocking=False):raise HTTPException(429,'ИИ сейчас занят. Попробуйте через несколько секунд.')
        turn=uuid4()
        try:
            v.session.execute(text("INSERT INTO assistant_turns(turn_id,conversation_id,request_key,content,status,prompt_version,model_selection,deadline_at,workflow,resume_turn_id,execution_engine) VALUES (:id,:conversation,:key,:content,'running',:prompt,CAST(:model AS jsonb),:deadline,CAST(:workflow AS jsonb),:resume,:engine)"),
                dict(id=turn,conversation=identity,key=command.idempotency_key,content=message_content,prompt=version,model=svc.dump(selected_model) if selected_model is not None else None,deadline=svc.now()+timedelta(seconds=svc.turn_timeout_seconds(preference['selection'],v.principal.site_id)),workflow=svc.dump(resumed_workflow) if resumed_workflow else None,resume=command.resume_turn_id,engine=execution_engine))
            if selected:
                v.session.execute(text('INSERT INTO assistant_turn_attachments(turn_id,attachment_id,conversation_id,position) VALUES (:turn,:file,:conversation,:position)'),
                    [dict(turn=turn,file=file_id,conversation=identity,position=position) for position,file_id in enumerate(selected)])
            title=command.content or ('Файл: '+files[0]['original_name'])
            v.session.execute(text("UPDATE assistant_conversations SET updated_at=now(),title=CASE WHEN NOT title_manually_set AND title='Новый диалог' THEN :title ELSE title END WHERE conversation_id=:id"),dict(id=identity,title=title[:100]))
            v.session.commit()
        except BaseException:svc.SLOTS.release();raise
        from app import ai_settings
        credential, credential_source = ai_settings.credentials(v.principal.site_id)
        background.add_task(svc.run_turn,app,v.principal,identity,turn,forwarded(request),credential,credential_source)
        return dict(turn_id=turn,status='running')

    @app.post(BASE+'/actions/{identity}/reject')
    async def reject(identity:UUID,v=Depends(views)):
        row=await run_in_threadpool(svc.action,v.session,v.principal,identity,lock=True)
        if row['status']=='proposed' and svc.action_uses_graph(v.session,row):
            from app.assistant.graph_actions import decide
            return await decide(app,v.session,v.principal,row,'reject')
        return svc.reject(v.session,v.principal,row)

    @app.post(BASE+'/actions/{identity}/confirm')
    async def confirm(identity:UUID,command:ConfirmAction,request:Request,response:Response,background:BackgroundTasks,v=Depends(views)):
        row=await run_in_threadpool(svc.action,v.session,v.principal,identity,lock=True)
        if command.payload_sha256!=row['payload_sha256']:raise HTTPException(409,'Состав предложения изменился')
        if row['status']=='uncertain' and row['tool_name']=='instruction_generate':
            return await run_in_threadpool(svc.reconcile_instruction_generation,v,row,request)
        if row['status']=='uncertain' and row['tool_name']=='workbook_operation_apply':
            return await run_in_threadpool(svc.reconcile_workbook_operation,v,row,request)
        if row['status']=='uncertain' and row['tool_name'] in ('document_analysis_create','document_analysis_existing','document_analysis_cancel','document_analysis_retry','document_analysis_undo','training_plan_change','document_analysis_delete','document_clarification_resolve'):
            return await run_in_threadpool(svc.reconcile_document_action,v,row,request)
        if row['status']=='uncertain' and row['tool_name']=='document_candidate_confirm':
            return await run_in_threadpool(svc.reconcile_document_decision,v,row,request)
        if row['status']=='uncertain' and row['tool_name'] in ('staff_create','staff_account_edit','staff_credentials_reset','application_decide'):
            return await run_in_threadpool(svc.reconcile_management_action,v,row,request)
        if row['status']!='proposed':return svc.public_action(row)
        if row['expires_at']<svc.now():raise HTTPException(409,'Предложение истекло. Подготовьте новое по свежим данным.')
        if row['turn_id']:
            source=v.session.execute(text('SELECT execution_engine,status FROM assistant_turns WHERE turn_id=:id'),
                                     dict(id=row['turn_id'])).first()
            if source and source.execution_engine=='v4' and source.status!='completed':
                raise HTTPException(409,'Дождитесь завершения ответа. Если он прерван, подготовьте новое предложение.')
        cookies=[];token=COOKIE_EFFECTS.set(cookies)
        try:
            if svc.action_uses_graph(v.session,row):
                from app.assistant.graph_actions import decide
                result=await decide(app,v.session,v.principal,row,'confirm',forwarded(request),command.secret_values)
            else:
                result=await svc.confirm(app,v.session,v.principal,row,forwarded(request),command.secret_values)
        finally:COOKIE_EFFECTS.reset(token)
        if row['tool_name']=='report_attach_and_submit' and result['status']=='succeeded':
            data=result['result']['data']
            if data.get('photo_analysis_requested'):
                background.add_task(app.state.automatic_photo_review,UUID(data['task']['id']),data['task']['revision'],v.principal)
        for cookie in cookies:response.raw_headers.append((b'set-cookie',cookie.encode('latin-1')))
        return result

    @app.post(BASE+'/mcp')
    async def mcp(request:Request,v=Depends(views)):
        """Pinned MCP 2025-06-18, stateless Streamable HTTP JSON responses, session auth."""
        accept=request.headers.get('accept','')
        if 'application/json' not in accept or 'text/event-stream' not in accept:raise HTTPException(406,'MCP Accept must include application/json and text/event-stream')
        if request.headers.get('content-length','0').isdigit() and int(request.headers.get('content-length','0'))>65536:raise HTTPException(413,'Слишком большой запрос MCP')
        raw=await request.body()
        if len(raw)>65536:raise HTTPException(413,'Слишком большой запрос MCP')
        try:message=json.loads(raw)
        except ValueError:return JSONResponse(dict(jsonrpc='2.0',id=None,error=dict(code=-32700,message='Parse error')))
        identity=message.get('id') if isinstance(message,dict) else None
        def error(code,message):return dict(jsonrpc='2.0',id=identity,error=dict(code=code,message=message))
        if not isinstance(message,dict) or message.get('jsonrpc')!='2.0' or not isinstance(message.get('method'),str):return error(-32600,'Invalid request')
        method=message['method'];params=message.get('params',{})
        if not isinstance(params,dict):return error(-32602,'Invalid params')
        if method=='notifications/initialized':return Response(status_code=202)
        if identity is None:return Response(status_code=202)
        if not isinstance(identity,(str,int)) or isinstance(identity,bool):return error(-32600,'Invalid id')
        version='2025-06-18'
        if method!='initialize' and request.headers.get('mcp-protocol-version','2025-03-26')!=version:raise HTTPException(400,'Unsupported MCP protocol version')
        result={}
        if method=='initialize':result=dict(protocolVersion=version,capabilities=dict(tools=dict(listChanged=False),prompts=dict(listChanged=False)),serverInfo=dict(name='FixRateAI',version='1.0.0'),instructions='Write tools only prepare proposals. The signed-in owner confirms them in /assistant; model tools cannot confirm.')
        elif method=='ping':pass
        elif method=='tools/list':
            tools=[]
            for tool in available(app,v.principal.role).values():
                if tool.name=='report_attach_and_submit':continue  # Native v4 dialogue only.
                description=describe(app,tool)
                from app.assistant.tools import file_fields
                if tool.mode=='write' or file_fields(app,tool):
                    description['inputSchema']['properties']['conversation_id']=dict(type='string',format='uuid',description='Existing private chat in /assistant')
                    description['inputSchema']['required'].append('conversation_id')
                tools.append(description)
            result=dict(tools=tools)
        elif method=='prompts/list':result=dict(prompts=[dict(name=a['id'],description=a['description'],arguments=[]) for a in AGENTS])
        elif method=='prompts/get':
            if not isinstance(params.get('name'),str) or params['name'] not in {a['id'] for a in AGENTS}:return error(-32602,'Unknown prompt')
            result=dict(messages=[dict(role='user',content=dict(type='text',text=svc.prompt(params['name'])))])
        elif method=='tools/call':
            if not isinstance(params.get('name'),str):return error(-32602,'Tool name must be a string')
            tool=available(app,v.principal.role).get(params.get('name'))
            if tool is None or tool.name=='report_attach_and_submit':return error(-32602,'Unknown or unavailable tool')
            try:
                arguments=params.get('arguments',{})
                if not isinstance(arguments,dict):raise HTTPException(422,'Аргументы должны быть объектом')
                arguments=dict(arguments);thread_id=arguments.pop('conversation_id',None)
                EXPECTED_PRINCIPAL.set((v.principal.user_id,v.principal.site_id,v.principal.role))
                from app.assistant.tools import file_fields
                if tool.mode=='write' or file_fields(app,tool):
                    try:thread_id=UUID(thread_id)
                    except (ValueError,TypeError,AttributeError):raise HTTPException(422,'Укажите conversation_id своего диалога')
                    thread=svc.conversation(v.session,v.principal,thread_id)
                    SCOPE.set((thread_id,v.principal.user_id,v.principal.site_id,v.principal.role))
                    if tool.name not in available(app,v.principal.role,'assistant'):raise HTTPException(403,'Инструмент недоступен агенту диалога')
                    if tool.mode=='write':value=await svc.propose(app,v.session,v.principal,thread,tool,arguments,'Предложение MCP: '+tool.title,forwarded(request))
                    else:value=bounded(await invoke(app,tool,validate_arguments(app,tool,arguments),forwarded(request)))
                else:value=bounded(await invoke(app,tool,validate_arguments(app,tool,arguments),forwarded(request)))
                result=dict(content=[dict(type='text',text=svc.dump(value))],isError=False)
            except HTTPException as exc:result=dict(content=[dict(type='text',text=str(exc.detail))],isError=True)
        else:return error(-32601,'Method not found')
        return dict(jsonrpc='2.0',id=identity,result=result)

    @app.get(BASE+'/mcp',include_in_schema=False)
    def mcp_no_stream(v=Depends(views)):
        raise HTTPException(405,'This MCP endpoint uses JSON responses without a standalone SSE stream',headers={'Allow':'POST'})

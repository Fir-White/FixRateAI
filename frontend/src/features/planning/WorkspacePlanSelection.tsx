import {useCallback,useEffect,useRef,useState} from 'react';
import {useBeforeUnload,useBlocker} from 'react-router-dom';
import {planningWorkspacesApi as api,type SelectWorkspacePlan} from '@/shared/api/planningWorkspaces';
import {ApiError} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';
import {LoadingState,ErrorState} from '@/shared/ui/States';
import {Modal} from '@/shared/ui/Modal';
import type {DraftRecord} from '@/shared/api/draftPlans';

function SelectionGuard() {
  const guard=useBlocker(true);
  useBeforeUnload(useCallback(event=>{event.preventDefault();event.returnValue='';},[]));
  return guard.state==='blocked'?<Modal open title="Проверяется выбор версии" onClose={()=>guard.reset()}>
    <p>Дождитесь ответа или повторите ту же команду. Переход сейчас может потерять состояние попытки.</p>
    <Button onClick={()=>guard.reset()}>Остаться и проверить выбор</Button>
  </Modal>:null;
}

export default function WorkspacePlanSelection({workspaceId,record,available,newerVersion}:{workspaceId:string;record:DraftRecord;available:boolean;newerVersion:boolean}) {
  const [refresh,setRefresh]=useState(0),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [pending,setPending]=useState<SelectWorkspacePlan|null>(null),[conflict,setConflict]=useState(false),[ack,setAck]=useState(false);
  const running=useRef(false),mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  const locked=busy||pending!==null;
  const query=useApiQuery(()=>api.read(workspaceId),[workspaceId,refresh]);
  function readAgain(){if(locked)return;setConflict(false);setError('');setRefresh(value=>value+1);}
  async function save(command:SelectWorkspacePlan) {
    if(running.current)return;
    running.current=true;setBusy(true);setError('');setPending(command);setAck(false);
    try {
      await api.selectPlan(workspaceId,command);
      if(mounted.current){setAck(true);setPending(null);setRefresh(value=>value+1);}
    } catch(reason) {
      if(!mounted.current)return;
      setError(reason instanceof ApiError&&reason.status===409?
        'Подготовка или выбранная связь изменились. Перечитайте подготовку перед новым выбором.':
        reason instanceof Error?reason.message:'Выбор версии не подтверждён.');
      if(reason instanceof ApiError&&reason.status>=400&&reason.status<500&&![401,408].includes(reason.status)) {
        setPending(null);setConflict(true);
      }
    } finally {running.current=false;if(mounted.current)setBusy(false);}
  }
  const body=query.status==='success'?query.data:null,selected=body?.selected_plan;
  const matches=selected?.draft_id===record.draft_id;
  const current=matches&&selected?.revision===record.revision&&!selected.stale;
  const mayChoose=body?.readiness.select_plan?.allowed===true;
  return <section className="space-y-3 rounded-xl border border-line p-3" aria-label="Результат выбранной подготовки">
    {locked&&<SelectionGuard/>}
    <h3 className="font-semibold">Версия для подготовки</h3>
    <p>Открыта версия {record.revision}. Изменится только ссылка результата; план, календарь и назначения не меняются.</p>
    {ack&&<p role="status">Команда выбора выполнена. Текущая связь проверяется отдельным чтением.</p>}
    {query.status==='loading'&&<LoadingState label="Читаем выбранный результат подготовки"/>}
    {query.status==='error'&&<ErrorState description={query.error}/>}
    {body&&<>
      {selected&&<p>Для подготовки выбрана версия {selected.revision}.</p>}
      {!matches&&<Callout>Этот план не связан с выбранной подготовкой. Откройте её сохранённый результат; произвольная подмена плана недоступна.</Callout>}
      {selected?.stale&&<Callout>Подготовка изменена. Показан результат прежнего состава. Для нового состава сохраните новый месячный черновик; выбор версии не снимает это предупреждение.</Callout>}
      {newerVersion&&<p className="text-sm text-muted">Есть более новая версия плана. Просмотр истории не меняет выбранный результат.</p>}
      {!available&&<p className="text-sm">Точная открытая версия пока не подтверждена. Перечитайте план или откройте конкретную версию через историю.</p>}
      {!mayChoose&&<p className="text-sm">Нет права изменять выбранный результат подготовки.</p>}
      {mayChoose&&matches&&!selected?.stale&&!current&&!pending&&<Button disabled={!available||conflict||busy} onClick={()=>void save({
        request_id:crypto.randomUUID(),expected_revision:body.revision,draft_id:record.draft_id,plan_revision:record.revision,
      })}>Выбрать эту версию для подготовки</Button>}
    </>}
    {error&&<div role="alert"><Callout tone="warning">{error}</Callout></div>}
    {pending&&<><p className="text-sm">Результат выбора пока не подтверждён. Повторяется только исходная команда для версии {pending.plan_revision}.</p>
      <Button variant="secondary" disabled={busy} onClick={()=>void save(pending)}>{busy?'Сохраняем выбор…':'Повторить тот же выбор версии'}</Button></>}
    <Button variant="secondary" disabled={locked} onClick={readAgain}>Перечитать подготовку</Button>
    <p className="text-sm text-muted">Выбор версии не подтверждает заново актуальность нормативов, ресурсов или готовность к выпуску.</p>
  </section>;
}

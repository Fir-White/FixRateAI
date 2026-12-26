import {useEffect,useRef,useState} from 'react';
import {Link,useBlocker} from 'react-router-dom';
import {planningWorkspacesApi as api,type PlanningPreparation,type CreatePreparation,type UpdatePreparation,type WorkspacePeriod} from '@/shared/api/planningWorkspaces';
import {workbooks,type WorkbookVersion} from '@/shared/api/workbooks';
import {ApiError} from '@/shared/api/request';
import {useSession} from '@/shared/session/SessionContext';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {formatDateTime} from '@/shared/lib/format';
import {Button,buttonClassName} from '@/shared/ui/Button';
import {FieldCaption,Input,Select} from '@/shared/ui/Form';
import {Callout} from '@/shared/ui/Callout';
import {LoadingState,ErrorState} from '@/shared/ui/States';
import {Modal} from '@/shared/ui/Modal';
import {PlanningPages} from './PlanningChoices';
import {WorkspaceSourceScope} from './WorkspaceSourceScope';
import {WorkspaceComposition} from './WorkspaceComposition';

type Attempt={kind:'create';siteId:string;body:CreatePreparation}|{kind:'update';id:string;body:UpdatePreparation};
type DraftFields={title:string;kind:string;year:string;month:string};
function useSave(onSaved:(value:PlanningPreparation)=>void) {
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[pending,setPending]=useState<Attempt|null>(null);
  const mounted=useRef(false),running=useRef(false);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  async function save(attempt:Attempt) {
    if(running.current)return;
    running.current=true;setBusy(true);setError('');setPending(attempt);
    try {
      const saved=attempt.kind==='create'?await api.create(attempt.body,attempt.siteId):await api.update(attempt.id,attempt.body);
      const current=pending&&attempt.kind==='update'?await api.read(attempt.id):saved;
      if(mounted.current){setPending(null);onSaved(current);}
    } catch(reason) {
      if(!mounted.current)return;
      setError(reason instanceof ApiError&&reason.status===409?'Сохранение не выполнено из-за конфликта. Сверьте сохранённую версию; ваш ввод остаётся в форме.':
        reason instanceof Error?reason.message:'Не удалось сохранить подготовку');
      if(reason instanceof ApiError&&reason.status>=400&&reason.status<500&&![401,408].includes(reason.status))setPending(null);
    } finally {running.current=false;if(mounted.current)setBusy(false);}
  }
  return {save,busy,pending,locked:busy||pending!==null,error,
    feedback:<>{error&&<div role="alert"><Callout tone="danger">{error}</Callout></div>}
      {pending&&!busy&&<Callout><p>Ответ о сохранении не получен. Ввод сохранён в открытой форме; повторяется только прежний запрос.</p>
        <Button variant="secondary" onClick={()=>void save(pending)}>Проверить и повторить сохранение</Button></Callout>}</>};
}

function PeriodFields({kind,setKind,year,setYear,month,setMonth}:{kind:string;setKind:(v:string)=>void;year:string;setYear:(v:string)=>void;month:string;setMonth:(v:string)=>void}) {
  return <div className="grid gap-3 sm:grid-cols-3">
    <label><FieldCaption>Период подготовки</FieldCaption><Select aria-label="Период подготовки" value={kind} onChange={e=>setKind(e.target.value)}>
      <option value="unknown">Пока неизвестен</option><option value="month">Один месяц</option><option value="year">Год</option>
    </Select></label>
    {kind!=='unknown'&&<label><FieldCaption>Подтверждённый год</FieldCaption><Input aria-label="Подтверждённый год" type="number" min={2000} max={2200} step={1} required value={year} onChange={e=>setYear(e.target.value)}/></label>}
    {kind==='month'&&<label><FieldCaption>Месяц подготовки</FieldCaption><Select aria-label="Месяц подготовки" required value={month} onChange={e=>setMonth(e.target.value)}>
      <option value="">Выберите месяц</option>{['Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь'].map((name,i)=><option key={i} value={i+1}>{name}</option>)}
    </Select></label>}
  </div>;
}
function periodValue(kind:string,year:string,month:string):WorkspacePeriod|null {
  return kind==='unknown'?null:kind==='month'?{kind:'month',year:Number(year),month:Number(month)}:{kind:'year',year:Number(year),month:null};
}

export default function PlanningWorkspaceEntry({workspaceId,siteName,mayEdit,onSelect}:{workspaceId:string;siteName:string;mayEdit:boolean;onSelect:(id:string)=>void}) {
  return workspaceId?<PreparationDetails key={workspaceId} id={workspaceId} siteName={siteName} onSelect={onSelect}/>:
    <PreparationList siteName={siteName} mayEdit={mayEdit} onSelect={onSelect}/>;
}
function PreparationList({siteName,mayEdit,onSelect}:{siteName:string;mayEdit:boolean;onSelect:(id:string)=>void}) {
  const siteId=useSession().profile?.siteId;
  const [offset,setOffset]=useState(0),[title,setTitle]=useState('Подготовка обслуживания'),[intent,setIntent]=useState<'calculate'|'transfer'>('calculate');
  const [kind,setKind]=useState('unknown'),[year,setYear]=useState(''),[month,setMonth]=useState('');
  const query=useApiQuery(()=>api.list(offset),[offset]);
  const writer=useSave(value=>onSelect(value.workspace_id));
  return <section className="space-y-5" aria-label="Подготовка обслуживания">
    <div><h2 className="text-xl font-semibold">Подготовить обслуживание</h2><p className="mt-2 text-sm text-muted">Объект: {siteName}. Начните с известных сведений. Файл, оборудование и год можно уточнить позже.</p></div>
    {mayEdit&&siteId&&<form className="space-y-4 rounded-xl border border-line p-4" onSubmit={e=>{e.preventDefault();if(writer.locked)return;void writer.save({kind:'create',siteId,body:{
      request_id:crypto.randomUUID(),expected_revision:0,title,intent,period:periodValue(kind,year,month),system_ids:[],source_refs:[]}});}}>
      <fieldset disabled={writer.locked} className="space-y-4"><legend className="sr-only">Новая подготовка</legend>
        <label className="block"><FieldCaption>Название подготовки</FieldCaption><Input aria-label="Название подготовки" required maxLength={256} value={title} onChange={e=>setTitle(e.target.value)}/></label>
        <label className="block"><FieldCaption>Что нужно получить</FieldCaption><Select aria-label="Что нужно получить" value={intent} onChange={e=>setIntent(e.target.value as typeof intent)}>
          <option value="calculate">Рассчитать новый план</option><option value="transfer">Перенести готовое расписание</option>
        </Select></label>
        <PeriodFields {...{kind,setKind,year,setYear,month,setMonth}}/>
        <p className="text-sm text-muted">Сейчас сохраняется только подготовка. Нормативы, задания и назначения не создаются; календарь не меняется.</p>
        <Button type="submit" disabled={!title.trim()}>Создать подготовку</Button>
      </fieldset>{writer.feedback}
    </form>}
    <h3 className="font-semibold">Продолжить сохранённую подготовку</h3>
    {query.status==='loading'&&<LoadingState/>}{query.status==='error'&&<ErrorState description={query.error}/>}
    {query.status==='success'&&<>{!query.data.total&&<p>Сохранённых подготовок пока нет.</p>}
      <ul className="space-y-2">{query.data.items.map(value=><li key={value.workspace_id}><Button variant="secondary" className="max-w-full whitespace-normal text-left" onClick={()=>onSelect(value.workspace_id)}>
        {value.title} · {value.period?`${value.period.year}${value.period.kind==='month'?`-${String(value.period.month).padStart(2,'0')}`:''}`:'Период не указан'} · редакция {value.revision}
      </Button></li>)}</ul><PlanningPages offset={offset} total={query.data.total} onPage={setOffset}/></>}
  </section>;
}
function PreparationDetails({id,siteName,onSelect}:{id:string;siteName:string;onSelect:(id:string)=>void}) {
  const [refresh,setRefresh]=useState(0),[saved,setSaved]=useState<PlanningPreparation|null>(null);
  const [recovery,setRecovery]=useState<DraftFields|null>(null);
  const query=useApiQuery(()=>api.read(id),[id,refresh]);
  if(query.status==='loading'&&!saved)return <LoadingState/>;
  if(query.status==='error'&&!saved)return <ErrorState description={query.error} action={<Button onClick={()=>setRefresh(value=>value+1)}>Повторить чтение подготовки</Button>}/>;
  const record=saved??query.data;
  if(!record)return null;
  return <PreparationEditor key={`${id}:${record.revision}`} record={record} siteName={siteName}
    recovery={recovery} onClearRecovery={()=>setRecovery(null)} onSaved={value=>{setRecovery(null);setSaved(value);}}
    onReload={draft=>{if(draft)setRecovery(draft);setSaved(null);setRefresh(value=>value+1);}} onBack={()=>onSelect('')}/>;
}
function PreparationEditor({record,siteName,onSaved,onReload,onBack,recovery,onClearRecovery}:{record:PlanningPreparation;siteName:string;onSaved:(v:PlanningPreparation)=>void;onReload:(draft?:DraftFields)=>void;onBack:()=>void;recovery:DraftFields|null;onClearRecovery:()=>void}) {
  const [title,setTitle]=useState(record.title),[kind,setKind]=useState<string>(record.period?.kind??'unknown');
  const [year,setYear]=useState(record.period?String(record.period.year):''),[month,setMonth]=useState(record.period?.kind==='month'?String(record.period.month):'');
  const [choosing,setChoosing]=useState(false);
  const [editingScope,setEditingScope]=useState<number|null>(null),[removing,setRemoving]=useState<number|null>(null);
  const [openedScopes,setOpenedScopes]=useState<Set<number>>(()=>new Set()),[dirtyScope,setDirtyScope]=useState<number|null>(null);
  const [planPending,setPlanPending]=useState(false);
  const writer=useSave(value=>{setTitle(value.title);onSaved(value);});
  const locked=writer.locked||planPending;
  const period=periodValue(kind,year,month);
  const dirty=title!==record.title||JSON.stringify(period)!==JSON.stringify(record.period);
  const unsaved=dirty||dirtyScope!==null;
  const guard=useBlocker(unsaved||locked);
  const canEdit=record.readiness.save_preparation?.allowed===true;
  const sourceEdit=record.readiness.select_source?.allowed===true;
  const path=`/planning?${new URLSearchParams({mode:'workspace',workspace:record.workspace_id})}`;
  useEffect(()=>{
    if(!unsaved&&!locked)return;
    const warn=(event:BeforeUnloadEvent)=>{event.preventDefault();};
    window.addEventListener('beforeunload',warn);
    return()=>window.removeEventListener('beforeunload',warn);
  },[unsaved,locked]);
  function attach(book:WorkbookVersion) {
    if(locked||unsaved)return;
    void writer.save({kind:'update',id:record.workspace_id,body:{request_id:crypto.randomUUID(),expected_revision:record.revision,
      source_refs:[...record.source_refs,{source_kind:'workbook',book_id:book.book_id,version:book.version,source_sha256:book.sha256,sheet:null,rows:null}]}});
  }
  function saveSources(source_refs:PlanningPreparation['source_refs']) {
    if(locked||dirty||!sourceEdit)return;
    void writer.save({kind:'update',id:record.workspace_id,body:{request_id:crypto.randomUUID(),expected_revision:record.revision,source_refs}});
  }
  return <section className="space-y-5" aria-label="Сохранённая подготовка обслуживания">
    {guard.state==='blocked'&&<Modal open title="В подготовке есть несохранённые изменения" onClose={()=>guard.reset()}>
      <p>{locked?'Дождитесь ответа или проверьте прежнюю попытку сохранения.':'Изменения сведений и выбора строк останутся только в этой вкладке. Уйти без сохранения?'}</p>
      <div className="mt-3 flex flex-wrap gap-2"><Button onClick={()=>guard.reset()}>Остаться в подготовке</Button>
        {!locked&&<Button variant="secondary" onClick={()=>guard.proceed()}>Уйти без сохранения</Button>}</div>
    </Modal>}
    <div className="flex flex-wrap gap-2"><Button variant="secondary" disabled={locked||unsaved} onClick={onBack}>Все подготовки</Button>
      <Button variant="secondary" disabled={locked||dirtyScope!==null} onClick={()=>onReload(dirty?{title,kind,year,month}:undefined)}>{dirty?'Сверить сохранённую версию':'Перечитать сохранённое'}</Button></div>
    <header className="space-y-2"><h2 className="text-xl font-semibold">{record.title}</h2><p>Объект: {siteName} · {record.timezone}</p>
      <p className="text-sm text-muted">{record.intent==='calculate'?'Расчёт нового плана':'Перенос готового расписания'} · редакция {record.revision} · сохранено {formatDateTime(record.updated_at,record.timezone)}</p>
      <p role="status">{writer.busy?'Сохраняем подготовку…':writer.pending?'Результат сохранения требует проверки':unsaved?'Есть несохранённые изменения':'Подготовка сохранена на сервере'}</p>
      <Link to={path} onClick={event=>{if(unsaved||locked)event.preventDefault();}} className="text-sm text-accent underline">Ссылка на эту подготовку</Link>
    </header>
    {recovery&&<Callout><p>Предыдущий несохранённый ввод оставлен в этой вкладке для сверки. Ниже показана сохранённая серверная версия.</p>
      <p className="break-words">Ваше название: {recovery.title}. Период: {recovery.kind==='unknown'?'не указан':`${recovery.year}${recovery.kind==='month'?`-${recovery.month}`:''}`}.</p>
      <div className="mt-2 flex flex-wrap gap-2"><Button variant="secondary" disabled={writer.locked||!canEdit} onClick={()=>{
        setTitle(recovery.title);setKind(recovery.kind);setYear(recovery.year);setMonth(recovery.month);onClearRecovery();
      }}>Вернуть мой ввод для сверки</Button>
      <Button variant="secondary" disabled={writer.locked} onClick={onClearRecovery}>Оставить серверную версию</Button></div>
    </Callout>}
    <form className="space-y-4 rounded-xl border border-line p-4" onSubmit={e=>{e.preventDefault();if(locked||!canEdit||dirtyScope!==null)return;void writer.save({
      kind:'update',id:record.workspace_id,body:{request_id:crypto.randomUUID(),expected_revision:record.revision,title,period}});}}>
      <fieldset disabled={locked||!canEdit||dirtyScope!==null} className="space-y-4"><legend className="font-semibold">Основные сведения</legend>
        <label className="block"><FieldCaption>Название подготовки</FieldCaption><Input aria-label="Название подготовки" required maxLength={256} value={title} onChange={e=>setTitle(e.target.value)}/></label>
        <PeriodFields {...{kind,setKind,year,setYear,month,setMonth}}/>
        {canEdit&&<Button type="submit" disabled={!dirty||!title.trim()}>Сохранить подготовку</Button>}
      </fieldset>{writer.feedback}
    </form>
    <section className="space-y-3" aria-label="Источники подготовки"><h3 className="font-semibold">Исходные документы · {record.source_count}</h3>
      <p className="text-sm text-muted">Прикрепление фиксирует точную версию. Оно не подтверждает смысл строк и не переносит расписание в календарь.</p>
      {unsaved&&<p className="text-sm">Перед открытием другого источника или изменением связи сохраните сведения и выбор строк либо явно отмените выбор.</p>}
      {!record.source_count&&<p>Можно продолжить без файла или добавить доступную книгу.</p>}
      {record.source_count>record.source_refs.length&&<p>Подробности источников недоступны для текущей роли.</p>}
      <ul className="space-y-3">{record.source_refs.map((ref,index)=>{
        const state=record.source_states.find(value=>value.book_id===ref.book_id&&value.version===ref.version);
        const sourcePath=`/planning?${new URLSearchParams({workspace:record.workspace_id,book:ref.book_id,version:String(ref.version),...(ref.sheet?{sheet:ref.sheet}:{})})}`;
        return <li key={`${ref.book_id}:${ref.version}:${ref.sheet}`} className="space-y-1 rounded-xl border border-line p-3">
          <p className="break-words">{state?.filename??'Источник Excel'} · V{ref.version}{ref.sheet?` · ${ref.sheet}`:' · лист и строки ещё не выбраны'}</p>
          {ref.rows&&<p className="text-sm">Сохранено строк: {ref.rows.length}. Проверка действующих регламентов выполняется отдельно.</p>}
          {state?.newer_version_available&&<p className="text-sm">Есть более новая версия; выбранная версия не заменена.</p>}
          {state?.available===false?<p className="text-sm text-danger">Источник недоступен. Остальная подготовка сохранена.</p>:
            <Link to={sourcePath} className="text-accent underline" onClick={e=>{if(unsaved||locked)e.preventDefault();}}>Открыть выбранную версию Excel</Link>}
          {sourceEdit&&<div className="flex flex-wrap gap-2">
            <Button variant="secondary" disabled={locked||dirty||(dirtyScope!==null&&dirtyScope!==index)||state?.available===false} onClick={()=>{
              setOpenedScopes(previous=>new Set([...previous,index]));setEditingScope(editingScope===index?null:index);
            }}>Выбрать строки для расчёта</Button>
            <Button variant="ghost" disabled={locked||unsaved} onClick={()=>setRemoving(removing===index?null:index)}>Убрать источник из подготовки</Button>
          </div>}
          {removing===index&&<Callout><p>Удалить только эту связь? Сама книга, другие источники и календарь останутся.</p>
            <Button variant="secondary" disabled={locked||unsaved} onClick={()=>saveSources(record.source_refs.filter((_,at)=>at!==index))}>Подтвердить удаление связи</Button></Callout>}
          {openedScopes.has(index)&&<div hidden={editingScope!==index} inert={editingScope!==index}><WorkspaceSourceScope source={ref} disabled={locked||dirty}
            budget={300-record.source_refs.reduce((sum,item,at)=>sum+(at===index?0:item.rows?.length??0),0)}
            onDirtyChange={value=>setDirtyScope(previous=>value?index:previous===index?null:previous)}
            onSave={selected=>saveSources(record.source_refs.map((item,at)=>at===index?selected:item))}/></div>}
        </li>;
      })}</ul>
      {sourceEdit&&<><div className="flex flex-wrap gap-2">
        <Button variant="secondary" disabled={locked||unsaved||record.source_count>=20} onClick={()=>setChoosing(v=>!v)}>Выбрать сохранённую книгу</Button>
        {!unsaved&&!locked&&<Link className={buttonClassName('secondary')} to={`/planning/upload?workspace=${encodeURIComponent(record.workspace_id)}`}>Загрузить исходный Excel</Link>}
      </div>{dirty&&<p className="text-sm">Сначала сохраните изменённые сведения подготовки.</p>}
        {choosing&&<SourcePicker attached={record.source_refs} disabled={locked||unsaved} onAttach={attach}/>}</>}
    </section>
    {record.selected_plan&&<Callout><p>Месячный черновик сохранён: {record.selected_plan.title} · версия {record.selected_plan.revision}. Сохранение не выполняло выпуск.</p>
      {record.selected_plan.stale&&<p>Подготовка была изменена после этого расчёта. Открывается прежняя точная версия плана.</p>}
      <Link className="text-accent underline" to={`/planning?${new URLSearchParams({mode:'requirements',workspace:record.workspace_id,
        portfolio:record.selected_plan.draft_id,portfolio_revision:String(record.selected_plan.revision)})}`}>Открыть месячный план, распределение и нагрузку</Link>
    </Callout>}
    <WorkspaceComposition record={record} disabled={unsaved||writer.locked} onSaved={()=>onReload()} onPendingChange={setPlanPending}/>
    <section className="space-y-2"><h3 className="font-semibold">Следующие действия</h3>
      {record.issues.map(issue=><Callout key={issue.code}>{issue.message}</Callout>)}
      <p className="text-sm text-muted">{record.selected_plan?
        'Откройте сохранённую версию: условия, даты и бригады, нагрузка и потребность доступны внутри плана. Выпуск требует отдельного права и подтверждения.':
        'Предварительная подготовка не является утверждённым планом. Нагрузку и потребность можно проверить после сохранения подтверждённого состава в месячный черновик.'}</p>
    </section>
  </section>;
}
function SourcePicker({attached,disabled,onAttach}:{attached:PlanningPreparation['source_refs'];disabled:boolean;onAttach:(book:WorkbookVersion)=>void}) {
  const [offset,setOffset]=useState(0);
  const query=useApiQuery(()=>workbooks.list(offset),[offset]);
  if(query.status==='loading')return <LoadingState/>;
  if(query.status==='error')return <ErrorState description={query.error}/>;
  return <div className="space-y-3 rounded-xl border border-line p-4"><p className="text-sm">Выберите явно указанную сохранённую версию. Старые версии можно открыть в истории Excel.</p>
    <ul className="space-y-2">{query.data.items.map(book=><li key={book.book_id} className="flex flex-wrap items-center justify-between gap-2">
      <span className="min-w-0 break-words">{book.filename} · V{book.version}</span>
      <Button variant="secondary" disabled={disabled||attached.some(ref=>ref.book_id===book.book_id&&ref.version===book.version&&ref.sheet===null)} onClick={()=>onAttach(book)}>Прикрепить V{book.version}</Button>
    </li>)}</ul>{!query.data.total&&<p>Сохранённых книг нет. Можно загрузить исходный Excel или продолжить без файла.</p>}
    <PlanningPages offset={offset} total={query.data.total} onPage={setOffset}/>
  </div>;
}

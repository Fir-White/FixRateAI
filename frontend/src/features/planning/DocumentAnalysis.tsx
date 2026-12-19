import {lazy,Suspense,useEffect,useRef,useState} from 'react';
import {Link,useSearchParams} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';
import {useSession} from '@/shared/session/SessionContext';
import {hasPermission} from '@/shared/lib/roles';
import {SourceCalendar} from './SourceCalendar';
import {AnalysisExcelEditor} from './AnalysisExcelEditor';

const base='/api/v1/maintenance/document-analyses';
const DocumentMonth=lazy(()=>import('./DocumentMonth'));
type Page<T>={items:T[];total:number};
const metrics={systems:'Системы',equipment:'Оборудование',operations:'Операции ТО',regulations:'Регламенты',members:'Участники',conflicts:'Конфликты реестра'};
type Overview=Record<keyof typeof metrics,number>;
type Run={analysis_id:string;book_id?:string;filename:string;version:number;state:string;revision:number;error_code?:string;batch_pending?:boolean;
  training_revision?:number;training_state?:string;created_at?:string;updated_at?:string;external_consent?:boolean;
   source_sha256:string;manifest:{provider?:string;candidate_count?:number;relation_count?:number;linked_rows?:number;
    created_systems?:number;created_equipment?:number;updated_equipment?:number;unchanged_equipment?:number;
    school_operations?:number;school_created_operations?:number;school_excluded?:number;school_system_created?:number;
    registry_review?:number;registry_conflicts?:number;registry_waiting?:number;undone?:boolean;cancelled_orders?:number;
    retired_equipment?:number;preserved_equipment?:number;restored_equipment?:number;retired_systems?:number;
    progress?:{finished:number;total:number;skipped:number;reused:number;mapped:number};mapped?:number;reused_blocks?:number;
    blocks_finished?:number;blocks_total?:number;external_requests?:number;issues?:(string|{code:string})[]}};
type Candidate={id:string;kind:string;value:string;evidence:{sheet:string;address:string};
  effect?:string;
  verified_row?:{fields:Record<string,{sheet:string;address:string;text:string}>};
  measurement?:{amount:string;unit:string}|null;
  material?:{modification:string;unit:string;asset_code?:string;state:string;price?:string;currency?:string;price_analysis_id?:string};
  relations?:{id:string;kind:string;target_id:string}[]};
type Match={state:string;preview_sha256?:string;previous_analysis_id?:string;matches:{equipment_id:string;name:string;revision:number}[]};
const states:Record<string,string>={queued:'В очереди',running:'Анализируется',partial:'Нужна проверка',
  completed:'Завершён',failed:'Ошибка анализа',cancelled:'Отменён'};
const kinds:Record<string,string>={equipment:'Оборудование',component:'Комплектующее',system:'Система',location:'Место',
  operation:'Работа',norm:'Регламент',periodicity:'Периодичность',route:'Маршрут',point:'Точка обхода',time_window:'Окно',
  mark:'Отметка',shift:'Смена',price:'Цена',resource:'Ресурс',duration:'Длительность',labor:'Трудозатраты',
  ambiguity:'Неоднозначность',conflict:'Противоречие',duplicate:'Возможный дубль',item_code:'Артикул',
  modification:'Модификация',unit:'Единица измерения',currency:'Валюта'};
const links:Record<string,string>={belongs_to:'относится к',installed_in:'возможная установка в',requires:'требует',
  serviced_by:'обслуживается по',part_of:'часть',priced_at:'цена',located_at:'расположение',references:'ссылка'};
const pending=(run:Run)=>!!run.batch_pending||['queued','running'].includes(run.state);
const units:Record<string,string>={person_minute:'чел.-мин',minute:'мин',day:'сут.',week:'нед.',month:'мес.',year:'г.'};
const effects:Record<string,string>={create:'Оборудование добавлено',fill_serial:'Серийный номер дополнен',
  support:'Подтверждено источником без изменения полей',changed:'Запись изменилась после импорта',
  conflict:'Противоречие в источниках',waiting:'Ожидается система',confirmed:'Связь подтверждена инженером'};
const message=(e:unknown)=>e instanceof Error?e.message:'Нет ответа от сервера';

function EvidenceMatch({path}:{path:string}) {
  const [match,setMatch]=useState<Match>();
  const [reason,setReason]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const key=useRef('');
  async function check(confirm=false){
    setBusy(true);setError('');
    try {
      if(confirm&&match?.state==='exact'){
        const target=match.matches[0];
        key.current ||= crypto.randomUUID();
        await request(path+'/confirm',{method:'POST',body:JSON.stringify({request_id:key.current,
          equipment_id:target.equipment_id,equipment_revision:target.revision,preview_sha256:match.preview_sha256,
          reason:reason.trim()})});
        setMatch({state:'confirmed',matches:[target]});
      } else {
        const result=await request<Match>(path);
        setMatch(result);
        if(result.previous_analysis_id&&!reason)setReason('Повторная сверка той же ячейки и неизменённой ревизии оборудования');
        key.current='';
      }
    } catch(e){setError(message(e));} finally {setBusy(false);}
  }
  return <div className="space-y-2">
    {(!match||error)&&<Button variant="secondary" disabled={busy} onClick={()=>void check()}>Сверить с реестром</Button>}
    {match?.state==='exact'&&<div className="space-y-2">
      {match.previous_analysis_id&&<Link className="text-accent underline" to={`?mode=documents&analysis=${match.previous_analysis_id}`}>
        Вы подтверждали эту связь ранее. Открыть основание</Link>}
      <p>{match.matches[0].name} · ревизия {match.matches[0].revision}. Подтверждается только ссылка на источник.</p>
      <label className="block">Основание связи<input className="block w-full rounded border p-2" maxLength={1000}
        disabled={busy} value={reason} onChange={e=>{key.current='';setReason(e.target.value);}}/></label>
      <Button disabled={busy||!reason.trim()} onClick={()=>void check(true)}>Подтвердить связь</Button>
    </div>}
    {match&&match.state!=='exact'&&<p role="status">{match.state==='confirmed'?'Связь подтверждена':
      match.state==='historical'?'Это архивная версия':match.state==='conflict'?'Оборудование изменилось после подтверждения':
        'Нет однозначного совпадения по коду'}</p>}
    {error&&<p role="alert">{error}</p>}
  </div>;
}

function Pager({offset,total,size,onChange}:{offset:number;total:number;size:number;onChange:(n:number)=>void}){
  if(total<=size)return null;
  return <div className="flex flex-wrap items-center gap-2">
    <Button variant="secondary" disabled={!offset} onClick={()=>onChange(offset-size)}>Назад</Button>
    {offset+1}–{Math.min(offset+size,total)} из {total}
    <Button variant="secondary" disabled={offset+size>=total} onClick={()=>onChange(offset+size)}>Далее</Button>
  </div>;
}

function Candidates({id,waiting}:{id:string;waiting:boolean}){
  const [offset,setOffset]=useState(0);
  const [view,setView]=useState('all');
  const path=`${base}/${encodeURIComponent(id)}/candidates`;
  const query=useApiQuery(()=>request<Page<Candidate>>(`${path}?offset=${offset}&limit=25&view=${view}`),[path,offset,waiting,view]);
  if(!query.data)return <p role="status">{query.error||'Загрузка источников…'}</p>;
  const {items,total}=query.data;
  const names=new Map(items.map(n=>[n.id,n.value]));
  return <div className="space-y-3">
    <label>Показать <select value={view} onChange={e=>{setOffset(0);setView(e.target.value);}}>
      <option value="all">Все значения</option><option value="applied">Применённые и подтверждённые</option>
      <option value="review">Требуют проверки</option>
    </select></label>
    {!total&&<p>{view==='all'?'Нет распознанных значений. Исходная книга сохранена.':'Нет записей по этому фильтру.'}</p>}
    {items.map(n=><article key={n.id} className="space-y-2 border-t py-3 [overflow-wrap:anywhere]">
      <p className="text-sm text-muted">{kinds[n.kind]??n.kind} · {n.evidence.sheet}!{n.evidence.address}</p>
      <strong>{n.value}</strong>
      {n.effect&&effects[n.effect]&&<p>{effects[n.effect]}</p>}
      {n.verified_row&&<details>
        <summary className="cursor-pointer">Исходные ячейки строки</summary>
        {Object.values(n.verified_row.fields).map(f=><p key={f.address}>{f.sheet}!{f.address} · {f.text}</p>)}
      </details>}
      {n.measurement?<p>В единицах расчёта: {n.measurement.amount} {units[n.measurement.unit]}. Норма не утверждена.</p>:
        n.measurement===null&&<p>Значение или единица требуют уточнения. В расчёт не включено.</p>}
      {n.material&&<div className="space-y-1">
        <p>Модификация: {n.material.modification} · {n.material.unit}
          {n.material.asset_code&&` · оборудование ${n.material.asset_code}`}</p>
        {n.material.state==='conflict'?<Callout tone="warning">Цены расходятся. Значение не выбрано.</Callout>:
          n.material.state==='historical'?<p>Архивная версия</p>:<>
          <p>{n.material.price?`Наблюдаемая цена: ${n.material.price} ${n.material.currency}`:'Цена не установлена'}</p>
          {n.material.price_analysis_id&&n.material.price_analysis_id!==id&&
            <Link className="text-accent underline" to={`?mode=documents&analysis=${n.material.price_analysis_id}`}>Источник цены</Link>}
          {n.material.asset_code&&<p>{n.material.state==='matched'?'Сопоставлено с реестром. Монтаж и закупка не подтверждены.':
            'Ожидается подтверждение реестра или цены.'}</p>}
        </>}
      </div>}
      {n.relations?.map(r=><p key={r.id}>Предложенная связь: {links[r.kind]??r.kind} → {names.get(r.target_id)??'значение на другой странице'}</p>)}
      {n.kind==='equipment'&&<EvidenceMatch path={`${path}/${n.id}/matches`}/>}
    </article>)}
    <Pager offset={offset} total={total} size={25} onChange={setOffset}/>
  </div>;
}

function ImportActions({run,onChanged}:{run:Run;onChanged:()=>void}){
  const [confirm,setConfirm]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const key=useRef('');
  const m=run.manifest;
  if(m.undone)return <Callout>Импорт отменён. Выведено из эксплуатации: {m.retired_equipment??0}.
    Систем отключено: {m.retired_systems??0}. Полей восстановлено: {m.restored_equipment??0}.
    {m.cancelled_orders?` Отозвано нарядов: ${m.cancelled_orders}.`:''}
    {' '}Сохранено из-за изменений или зависимостей: {m.preserved_equipment??0}. История и исходная книга сохранены.</Callout>;
  if(run.batch_pending&&run.state==='partial')return null;
  const running=['running','queued'].includes(run.state);
  if(!running&&!m.provider)return null;
  async function submit(){
    if(busy)return;
    key.current ||= crypto.randomUUID();
    setBusy(true);setError('');
    try{
      await request(`${base}/${run.analysis_id}/${running?'cancel':'undo'}`,{method:'POST',
        body:JSON.stringify({request_id:key.current,expected_revision:run.revision})});
      onChanged();
    }catch(e){setError(message(e));setBusy(false);}
  }
  return <div className="space-y-2">
    {!confirm?<Button onClick={()=>setConfirm(true)}>{running?'Остановить анализ':'Отменить импорт'}</Button>:<>
      <p>{running?'Остановить обработку этой книги? Уже отправленные запросы могут быть платными.':
        'Отозвать данные этого импорта? Новые записи без зависимостей будут выведены из использования. Ручные правки и история сохранятся.'}</p>
      <Button disabled={busy} onClick={()=>void submit()}>{running?'Подтвердить остановку':'Подтвердить отмену импорта'}</Button>
      <Button disabled={busy} onClick={()=>setConfirm(false)}>Назад</Button>
    </>}
    {error&&<p role="alert">{error}</p>}
  </div>;
}

function RetryAnalysis({run,onChanged}:{run:Run;onChanged:()=>void}){
  const [,setParams]=useSearchParams();
  const [consent,allow]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,fail]=useState('');
  const key=useRef('');
  if(run.error_code==='EXTERNAL_OUTCOME_UNKNOWN')return <Callout tone="warning">Неизвестно, списана ли оплата. Повтор заблокирован до сверки с провайдером.</Callout>;
  async function retry(){
    if(busy)return;
    setBusy(true);fail('');
    key.current ||= crypto.randomUUID();
    try{
      const result=await request<Run>(`${base}/${run.analysis_id}/retry`,{method:'POST',body:JSON.stringify({
        expected_revision:run.revision,request_id:key.current,external_consent:consent})});
      setParams({mode:'documents',analysis:result.analysis_id});onChanged();
    }catch(e){fail(message(e));setBusy(false);}
  }
  return <details className="rounded-xl border border-line p-3 text-sm">
    <summary className="cursor-pointer font-semibold">Повторить анализ</summary>
    <p className="my-2">Создастся новый анализ. Сохранённый план останется в прежней версии.</p>
    {run.external_consent&&<label className="mb-3 block"><input type="checkbox" checked={consent} disabled={busy}
      onChange={e=>allow(e.target.checked)}/> Разрешаю повторную передачу одобренных ячеек в GigaChat. Запросы без подходящего кеша могут быть платными.</label>}
    <Button disabled={busy||!!run.external_consent&&!consent} onClick={()=>void retry()}>Начать повторный анализ</Button>
    {error&&<p role="alert">{error}</p>}
  </details>;
}

function BackgroundStatus({run}:{run:Run}){
  const p=run.manifest.progress;
  const seconds=run.created_at&&run.updated_at?Math.max(0,Math.floor((Date.parse(run.updated_at)-Date.parse(run.created_at))/1000)):0;
  const active=run.state==='running'||run.state==='queued';
  const incomplete=run.manifest.blocks_total!==run.manifest.blocks_finished;
  if(!active)return <p role="status" className="text-xs text-muted">
    {run.state==='failed'?`Ошибка анализа: ${run.error_code}. Проверьте документ.`:run.batch_pending?'Ожидаем остальные книги пакета.':
      incomplete?'Анализ неполный. Проверьте замечания.':`Анализ завершён · ${run.manifest.provider==='gigachat'?'GigaChat':'локальный разбор'}`}
  </p>;
  return <div className="space-y-2 rounded-xl border border-line bg-accent/5 p-4 text-sm">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <strong role="status">{p?.total?`Проверяем документ · ${Math.floor(100*p.finished/p.total)} %`:
        run.state==='queued'?'Файл принят · в очереди':'Проверяем структуру книги'}</strong>
      {!!seconds&&<span className="tabular-nums text-muted">{Math.floor(seconds/60)} мин {seconds%60} с</span>}
    </div>
    {!!p?.total&&<progress className="block h-2 w-full overflow-hidden rounded-full appearance-none bg-white/10 [&::-webkit-progress-bar]:bg-transparent [&::-webkit-progress-value]:bg-accent [&::-moz-progress-bar]:bg-accent" aria-label="Проверено блоков" value={p.finished} max={p.total}/>}
    {!!p?.skipped&&<p>Часть документа не проверена. Проверьте замечания.</p>}
    <p className="text-muted">Можно закрыть страницу. Результат придёт в уведомления. Перед выходом сохраните правки.</p>
  </div>;
}

function AnalysisResult({id,listed,timezone,refreshing,onChanged}:{id:string;listed?:Run;timezone?:string;refreshing:boolean;onChanged:()=>void}){
  const {profile}=useSession();
  const [params,setParams]=useSearchParams();
  const activeTab=params.get('tab')==='excel'?'excel':'plan';
  const excelSheet=params.get('sheet')??'';
  const excelRow=Number(params.get('excelRow'))||null;
  const excelHint=params.get('excelHint')??'';
  const excelMode=params.get('excelMode')==='norm'?'norm':'move';
  const excelFromDay=Number(params.get('excelFromDay'))||0;
  const excelToDay=Number(params.get('excelToDay'))||0;
  const excelPartRows=(params.get('excelPartRows')??'').split(',').map(Number).filter(n=>Number.isFinite(n)&&n>0);
  const excelTargetMin=Number(params.get('excelTargetMin'))||0;
  const excelCurrentMin=Number(params.get('excelCurrentMin'))||0;
  const excelAutoFix=excelRow?(
    (excelMode==='move'&&excelFromDay&&excelToDay)
      ? {
          mode:'move' as const,
          row:excelRow,
          fromDay:excelFromDay,
          toDay:excelToDay,
          title:params.get('excelTitle')??`Строка №${excelRow}`,
          fromPct:Number(params.get('excelFromPct'))||undefined,
          afterPct:Number(params.get('excelAfterPct'))||undefined,
        }
      : (excelMode==='norm'&&excelFromDay&&excelTargetMin)
        ? {
            mode:'norm' as const,
            row:excelRow,
            day:excelFromDay,
            partRows:excelPartRows,
            currentMin:excelCurrentMin,
            targetMin:excelTargetMin,
            title:params.get('excelTitle')??`Строка №${excelRow}`,
            fromPct:Number(params.get('excelFromPct'))||undefined,
            afterPct:Number(params.get('excelAfterPct'))||undefined,
          }
        : null
  ):null;
  const mayEditWorkbook=hasPermission(profile,'edit_source_workbook');
  const query=useApiQuery(()=>listed?Promise.resolve(listed):request<Run>(`${base}/${encodeURIComponent(id)}`),
    [id,listed?.revision,listed?.state],run=>!listed&&pending(run));
  const run=listed??query.data;
  if(!run)return <p role="status">{query.error||'Загрузка результата…'}</p>;
  const m=run.manifest;
  const clearExcelParams=(p:URLSearchParams)=>{
    p.delete('excelRow');
    p.delete('excelHint');
    p.delete('excelMode');
    p.delete('excelFromDay');
    p.delete('excelToDay');
    p.delete('excelPartRows');
    p.delete('excelTargetMin');
    p.delete('excelCurrentMin');
    p.delete('excelTitle');
    p.delete('excelFromPct');
    p.delete('excelAfterPct');
  };
  const switchTab=(next:'plan'|'excel')=>{
    setParams(prev=>{
      const p=new URLSearchParams(prev);
      if(next==='excel')p.set('tab','excel');
      else {
        p.delete('tab');
        clearExcelParams(p);
      }
      return p;
    });
  };
  const dismissExcelHint=()=>{
    setParams(prev=>{
      const p=new URLSearchParams(prev);
      clearExcelParams(p);
      return p;
    });
  };
  const info=<>
    <h3 className="break-words font-semibold">{run.filename} · версия {run.version}</h3>
    <p role="status">{m.undone?'Основания отозваны':states[run.state]} {run.error_code} {m.external_requests?`· запросов к GigaChat: ${m.external_requests}`:''}</p>
    <ImportActions run={run} key={run.revision} onChanged={onChanged}/>
    {run.batch_pending&&run.state==='partial'&&<p>Привязка строк начнётся после проверки остальных книг пакета.</p>}
  </>;
  return <section className="order-first min-w-0 space-y-4">
    {run.book_id&&!m.undone&&(
      <div role="tablist" aria-label="Представление графика" className="inline-flex flex-wrap gap-1.5 rounded-xl border border-line/70 bg-surface p-1">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab==='plan'}
          onClick={()=>switchTab('plan')}
          className={`rounded-lg px-4 py-2 text-sm font-medium transition duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${activeTab==='plan'?'bg-accent/15 text-accent border border-accent/40':'text-muted hover:text-ink border border-transparent'}`}
        >
          План и смены
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab==='excel'}
          onClick={()=>switchTab('excel')}
          className={`rounded-lg px-4 py-2 text-sm font-medium transition duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${activeTab==='excel'?'bg-accent/15 text-accent border border-accent/40':'text-muted hover:text-ink border border-transparent'}`}
        >
          Таблица Excel (исходник)
        </button>
      </div>
    )}
    {activeTab==='excel'&&run.book_id&&!m.undone?(
      <AnalysisExcelEditor
        bookId={run.book_id}
        version={run.version}
        initialSheet={excelSheet}
        focusRow={excelRow}
        focusHint={excelHint}
        autoFix={excelAutoFix}
        onDismissHint={dismissExcelHint}
        mayEdit={mayEditWorkbook}
        onOpenPlan={()=>switchTab('plan')}
        onSynced={(nextAnalysisId,_newVersion,sheet,openPlan)=>{
          setParams(prev=>{
            const p=new URLSearchParams(prev);
            p.set('mode','documents');
            p.set('analysis',nextAnalysisId);
            if(openPlan){
              p.delete('tab');
              clearExcelParams(p);
            } else {
              p.set('tab','excel');
              if(sheet)p.set('sheet',sheet);
            }
            p.delete('trainingVersion');
            return p;
          });
          onChanged();
        }}
      />
    ):<>
    {!m.undone&&run.state!=='cancelled'&&<BackgroundStatus run={run}/>}
    {!m.undone&&!pending(run)&&(run.state==='failed'||run.state==='cancelled'||m.blocks_total!==m.blocks_finished)&&
      <RetryAnalysis key={run.revision} run={run} onChanged={onChanged}/>}
    <SourceCalendarGate key={String(run.state==='cancelled')} path={`${base}/${encodeURIComponent(id)}`} enabled={!!timezone&&!m.undone&&(run.state!=='cancelled'||!!run.training_revision)&&!['ACCESS_REVOKED','INVALID_SOURCE'].includes(run.error_code??'')}>
      {info}
      {m.provider&&<>
      <p>{m.provider==='gigachat'?'GigaChat':'Локальный анализ'} · обработано блоков: {m.blocks_finished} из {m.blocks_total}{m.mapped?` · распознано ячеек таблицы: ${m.mapped}`:''}</p>
      <Callout>Найдено значений: {m.candidate_count}. Предложено связей: {m.relation_count??0}.
        Автоматически привязано строк к оборудованию: {m.linked_rows??0}.</Callout>
      {!m.undone&&!pending(run)&&<p>Создано систем: {(m.created_systems??0)+(m.school_system_created??0)}.
        {m.school_operations?` Привязано шаблонов операций ТО: ${m.school_operations} (новых: ${m.school_created_operations??0}). `: ' '}
        Добавлено оборудования: {m.created_equipment??0}. Дополнено: {m.updated_equipment??0}. Без изменений: {m.unchanged_equipment??0}.</p>}
      {!m.undone&&!!(m.registry_conflicts||m.registry_review||m.registry_waiting)&&<Callout tone="warning">
        Противоречий: {m.registry_conflicts??0}. Требуют проверки: {m.registry_review??0}. Ожидают данных: {m.registry_waiting??0}.
      </Callout>}
      {m.issues?.includes('EXTERNAL_QUOTA')?<Callout tone="warning">GigaChat ограничил запросы. Выполнен только локальный анализ, данные не передавались. Автоматические изменения не применены.</Callout>:
        m.issues?.includes('EXTERNAL_UNAVAILABLE')?<Callout tone="warning">GigaChat недоступен. Выполнен только локальный анализ без изменений реестра.</Callout>:
        m.issues?.some(i=>i!=='SEMANTIC_REVIEW_REQUIRED')&&<Callout tone="warning">Часть данных не удалось обработать. Проверьте источники.</Callout>}
      {timezone&&!pending(run)&&!m.undone&&<Suspense fallback={<p>Загрузка подготовки…</p>}>
        <DocumentMonth path={`${base}/${encodeURIComponent(id)}`} timezone={timezone}/>
      </Suspense>}
      {!m.undone&&<Candidates id={id} waiting={pending(run)||refreshing}/>}
      </>}
    </SourceCalendarGate>
    </>}
  </section>;
}

function SourceCalendarGate({path,enabled,children}:{path:string;enabled:boolean;children:React.ReactNode}){
  return enabled?<SourceCalendar path={path}>{children}</SourceCalendar>:<>{children}</>;
}

export default function DocumentAnalysis({timezone,school=false}:{timezone?:string;school?:boolean}){
  const [params,setParams]=useSearchParams();
  const selected=params.get('analysis')??'';
  const [offset,setOffset]=useState(0);
  const [files,setFiles]=useState<File[]>([]);
  const [external,setExternal]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [refresh,setRefresh]=useState(0);
  const key=useRef('');
  const mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  const overview=!selected&&offset===0;
  const runs=useApiQuery(()=>request<Page<Run>&{overview?:Overview;external_available?:boolean}>(`${base}?offset=${offset}${overview?'&overview=true':''}`),[offset,refresh,overview],
    page=>page.items.some(pending));
  const externalBlocked=runs.data?.external_available===false;
  function choose(list:FileList|null){
    if(busy)return;
    const next=Array.from(list??[]);
    key.current='';setExternal(false);
    const invalid=next.length>10||next.some(f=>!f.name.toLowerCase().endsWith('.xlsx')||f.size>5*1024*1024)
      ||next.reduce((size,f)=>size+f.size,0)>20*1024*1024;
    setError(invalid?'Выберите до 10 XLSX, по 5 МиБ на книгу и до 20 МиБ на пакет.':'');
    setFiles(invalid?[]:next);
  }
  async function upload(){
    if(!files.length||busy)return;
    setBusy(true);setError('');
    try{
      const data=new FormData();
      key.current ||= crypto.randomUUID();
      data.set('request_id',key.current);
      data.set('external_consent',String(external));
      files.forEach(file=>data.append('file',file));
      const result=await request<{items:{analysis_id:string}[]}>(base,{method:'POST',body:data});
      if(!mounted.current)return;
      setParams({mode:'documents',analysis:result.items[0].analysis_id});
      setRefresh(n=>n+1);setOffset(0);key.current='';setFiles([]);setExternal(false);
    }catch(e){setError(message(e));}finally{setBusy(false);}
  }
  return <div className="space-y-5">
    {(!selected||!school)&&<div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-lg font-semibold">{selected?'План из Excel':'Данные объекта'}</h2>
      {selected&&<label className="cursor-pointer rounded-lg border border-line bg-surface px-3 py-2 text-sm font-medium text-accent transition duration-300 hover:border-line-strong focus-within:outline">
        + Загрузить Excel<input aria-label="Выбрать файлы XLSX" type="file" className="sr-only" accept=".xlsx" multiple disabled={busy}
          onChange={e=>{choose(e.target.files);e.target.value='';}}/></label>}
    </div>}
    {selected&&school&&<div className="flex justify-end">
      <label className="cursor-pointer rounded-lg border border-line bg-surface px-3 py-1.5 text-xs font-medium text-accent transition duration-300 hover:border-line-strong focus-within:outline">
        + Загрузить другой Excel<input aria-label="Выбрать файлы XLSX" type="file" className="sr-only" accept=".xlsx" multiple disabled={busy}
          onChange={e=>{choose(e.target.files);e.target.value='';}}/></label>
    </div>}
    {!school&&runs.data?.overview&&<dl className="grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-6">
      {(Object.keys(metrics) as (keyof Overview)[]).map(k=><div key={k} className="rounded-xl border border-line p-3">
        <dt className="text-xs text-muted">{metrics[k]}</dt><dd className="mt-1 text-xl font-semibold">{runs.data?.overview?.[k]}</dd>
      </div>)}
    </dl>}
    {(!selected||files.length>0||error)&&<div className="space-y-4 rounded-2xl border border-dashed border-line-strong bg-white/[0.02] p-5 sm:p-7" onDragOver={e=>e.preventDefault()}
      onDrop={e=>{e.preventDefault();choose(e.dataTransfer.files);}}>
      <div><h3 className="text-lg font-semibold">Загрузите график или реестр Excel</h3>
        <p className="mt-1 text-sm text-muted">До 10 файлов XLSX по 5 МиБ. Таблицы, комплексы и даты распознаются автоматически.</p></div>
      {!selected&&<label className="inline-flex cursor-pointer rounded-lg border border-accent px-4 py-2 text-sm font-semibold text-accent focus-within:outline">
        Выбрать файлы XLSX<input type="file" className="sr-only" accept=".xlsx" multiple disabled={busy}
          onChange={e=>{choose(e.target.files);e.target.value='';}}/></label>}
      {files.map((f,i)=><p className="break-words text-sm font-medium" key={i}>{f.name} · {Math.ceil(f.size/1024)} КиБ</p>)}
      <label className={`block text-sm ${externalBlocked?'text-muted opacity-75':''}`}><input type="checkbox" checked={!externalBlocked&&external} disabled={busy||!files.length||externalBlocked}
        onChange={e=>{key.current='';setExternal(e.target.checked);}}/> Разрешаю передать одобренные технические ячейки в GigaChat (запросы могут быть платными)</label>
      {externalBlocked&&<p className="text-xs text-accent">Включён автономный локальный режим без передачи данных во внешний ИИ.</p>}
      <Button disabled={busy||!files.length} onClick={()=>void upload()}>{busy?'Загрузка…':'Начать анализ'}</Button>
      {selected&&<Button variant="ghost" disabled={busy} onClick={()=>choose(null)}>Отмена</Button>}
      {error&&<p role="alert">{error}</p>}
    </div>}
    <div className="grid min-w-0 grid-cols-1 gap-5">
      {(!school||runs.error||!!runs.data?.total)&&<section className="min-w-0 space-y-2">
        <h3 className="font-semibold">{school?'Документы объекта':'История анализа'}</h3>
        {runs.error&&<p role="alert">{runs.error}</p>}
        {runs.data?.total===0&&<p>Пока нет документов.</p>}
        <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">{runs.data?.items.map(r=><Link key={r.analysis_id} to={`?mode=documents&analysis=${r.analysis_id}`}
          aria-current={selected===r.analysis_id?'page':undefined}
          className="block min-w-0 break-words rounded-lg border border-line p-3 text-sm aria-current:text-accent">
          {selected===r.analysis_id&&<span className="block text-sm font-semibold">Открыто</span>}
          {r.filename} · v{r.version}<span className="mt-1 block text-xs text-muted">{r.manifest.undone?'Импорт отменён':
            r.training_revision?`План v${r.training_revision} · ${r.training_state==='released'?'Наряды сформированы':r.training_state==='approved'?'Согласован':'Черновик'}`:states[r.state]}
            {' · '}{r.created_at?new Date(r.created_at).toLocaleString('ru-RU'):r.analysis_id.slice(0,8)}</span>
        </Link>)}</div>
        <Pager offset={offset} total={runs.data?.total??0} size={25} onChange={setOffset}/>
      </section>}
      {selected&&<AnalysisResult key={`${selected}:${refresh}`} id={selected} timezone={timezone} onChanged={()=>setRefresh(n=>n+1)}
        refreshing={runs.data?.items.some(pending)??false} listed={runs.data?.items.find(r=>r.analysis_id===selected)}/>}
    </div>
  </div>;
}

import {lazy,Suspense,useEffect,useRef,useState} from 'react';
import {Link,useSearchParams} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import {Callout} from '@/shared/ui/Callout';
import {Modal} from '@/shared/ui/Modal';
import {useSession} from '@/shared/session/SessionContext';
import {hasPermission} from '@/shared/lib/roles';
import {TrainingBoard} from './TrainingBoard';
import {WorkList} from './SourceCalendar';
import {ClarificationsPanel,RowClarification} from './ClarificationsPanel';
const DocumentImportReview=lazy(()=>import('./DocumentImportReview').then(m=>({default:m.DocumentImportReview})));
import {AnalysisExcelEditor} from './AnalysisExcelEditor';
import type {Calendar} from './SourceCalendar';

const base='/api/v1/maintenance/document-analyses';
const DocumentMonth=lazy(()=>import('./DocumentMonth'));
type Page<T>={items:T[];total:number};
type Run={analysis_id:string;book_id?:string;filename:string;version:number;state:string;revision:number;error_code?:string;batch_pending?:boolean;
  training_revision?:number;training_state?:string;created_at?:string;updated_at?:string;external_consent?:boolean;deletable?:boolean;delete_token?:string|null;
  source_sha256:string;manifest:{provider?:string;candidate_count?:number;relation_count?:number;linked_rows?:number;
    engineering?:{rules:number;entities:number;ambiguities:number;rows:number;context_cells:number;rejected?:number;rejected_links?:number;local_facts?:number;
      categories?:Record<string,string>;points?:Record<string,number[]>};
    created_systems?:number;created_equipment?:number;updated_equipment?:number;unchanged_equipment?:number;
    school_operations?:number;school_created_operations?:number;school_excluded?:number;school_system_created?:number;
    source_tasks?:number;registry_review?:number;registry_conflicts?:number;registry_waiting?:number;undone?:boolean;
    cancelled_orders?:number;retired_equipment?:number;preserved_equipment?:number;restored_equipment?:number;retired_systems?:number;
    dispatch_pending?:boolean;sent_at?:string;
    progress?:{finished:number;total:number;skipped:number;reused:number;mapped:number;
      done?:number;steps?:number;stage?:string;cells?:number;checked?:number};mapped?:number;reused_blocks?:number;
    blocks_finished?:number;blocks_total?:number;external_requests?:number;issues?:(string|{code:string})[]}};
type Candidate={id:string;kind:string;value:string;evidence:{sheet:string;address:string};
  effect?:string;
  attributes?:Record<string,{sheet:string;address:string;text:string}>;
  registry?:{equipment_id:string};
  reason?:string;calendar_issue?:string;
  verified_row?:{fields:Record<string,{sheet:string;address:string;text:string}>};
  measurement?:{amount:string;unit:string}|null;
  material?:{modification:string;unit:string;asset_code?:string;state:string;price?:string;currency?:string;price_analysis_id?:string};
  relations?:{id:string;kind:string;target_id:string}[]};
type Match={state:string;preview_sha256?:string;previous_analysis_id?:string;matches:{equipment_id:string;name:string;revision:number}[]};
const fieldLabels:Record<string,string>={name:'Название',system_code:'Код системы',system_name:'Система',
  asset_code:'Инвентарный номер',serial_number:'Серийный номер',quantity:'Количество'};
const reasons:Record<string,string>={identity:'Уточните объект обслуживания',conflict:'Противоречие в источнике',
  unit:'Уточните единицу измерения',missing:'Не хватает данных',scope:'Уточните область действия',
  meaning:'Уточните значение',relation:'Проверьте связь'};
type CalendarResponse={calendar:Calendar|null;notice?:string};
const states:Record<string,string>={queued:'В очереди',running:'Обрабатывается',partial:'Нужна проверка',
  completed:'Готово',failed:'Не удалось обработать',cancelled:'Остановлено'};
const stateTone:Record<string,string>={queued:'bg-white/[0.06] text-ink-soft',running:'bg-accent/15 text-accent',
  partial:'bg-amber-400/10 text-amber-200',completed:'bg-accent/15 text-accent',failed:'bg-rose-400/10 text-rose-200',
  cancelled:'bg-white/[0.06] text-muted'};
const errorLabels:Record<string,string>={
  INVALID_SOURCE:'Не удалось прочитать файл как книгу Excel. Проверьте формат .xlsx и загрузите файл снова.',
  ANALYSIS_LIMIT:'Документ слишком большой для полного анализа. Файл сохранён, доступна известная часть.',
  EXTERNAL_OUTCOME_UNKNOWN:'Ответ GigaChat не получен. Пока списание не проверено, повторная отправка заблокирована. Файл сохранён.',
  EXTERNAL_QUOTA:'Внешний ИИ ограничил запросы. Выполнен локальный разбор без передачи данных.',
  EXTERNAL_UNAVAILABLE:'Внешний ИИ недоступен. Выполнен локальный разбор без передачи данных.',
  EXTERNAL_DISABLED:'Внешняя обработка отключена. Выполнен локальный разбор.',
  EXTERNAL_NOT_CONFIGURED:'Внешняя обработка не настроена. Выполнен локальный разбор.',
  EXTERNAL_SCOPE_POLICY_REQUIRED:'Для этой версии нет действующего разрешения на внешнюю обработку. Выполнен локальный разбор.',
  ACCESS_REVOKED:'Доступ к документу отозван.',
};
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
  calendar:'Распознано в составе графика. Отдельное подтверждение ячейки не требуется.',
  system_create:'Система добавлена',system_support:'Система уже есть в реестре',
  support:'Подтверждено источником без изменения полей',changed:'Запись изменилась после импорта',
  conflict:'Противоречие в источниках',waiting:'Ожидается система',confirmed:'Связь подтверждена инженером'};
const message=(e:unknown)=>e instanceof Error?e.message:'Нет ответа от сервера';
const cellColumn=(cell?:string)=>cell?.match(/^[A-Za-z]+/)?.[0]?.toUpperCase();
const errorText=(code?:string)=>code?(errorLabels[code]??'Не удалось завершить обработку документа. Файл сохранён.'):'';
const sessionStates:Record<string,string>={draft:'Черновик',approved:'Согласован',released:'Наряды сформированы'};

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

function BookHistory({book,current}:{book:string;current:string}){
  const [offset,setOffset]=useState(0);
  const history=useApiQuery(()=>request<Page<Run>>(`${base}?book_id=${encodeURIComponent(book)}&offset=${offset}`),
    [book,offset],page=>page.items.some(pending));
  if(!history.data)return <p role="status">{history.error||'Загружаем историю книги…'}</p>;
  return <section className="space-y-2 rounded-2xl border border-line p-4 text-sm">
    <h3 className="font-semibold">Версии и проверки книги</h3>
    {history.data.items.map(run=><Link className="block text-accent underline" key={run.analysis_id}
      aria-current={current===run.analysis_id?'page':undefined} to={`/documents?analysis=${run.analysis_id}&tab=history`}>
      Версия {run.version} · {run.created_at&&new Date(run.created_at).toLocaleString('ru-RU')} · {run.manifest.undone?'Импорт отменён':states[run.state]}
      {current===run.analysis_id?' · открыта':''}
    </Link>)}
    <Pager offset={offset} total={history.data.total} size={25} onChange={setOffset}/>
  </section>;
}

function Pager({offset,total,size,onChange}:{offset:number;total:number;size:number;onChange:(n:number)=>void}){
  if(total<=size)return null;
  return <div className="flex flex-wrap items-center gap-2">
    <Button variant="secondary" disabled={!offset} onClick={()=>onChange(offset-size)}>Назад</Button>
    {offset+1}–{Math.min(offset+size,total)} из {total}
    <Button variant="secondary" disabled={offset+size>=total} onClick={()=>onChange(offset+size)}>Далее</Button>
  </div>;
}

function Candidates({id,waiting,onOpenRow,calendar,onClarified}:{id:string;waiting:boolean;onOpenRow:(row:number,sheet?:string,column?:string)=>void;calendar:Calendar|null;onClarified:()=>void}){
  const [offset,setOffset]=useState(0);
  const [view,setView]=useState('review');
  const path=`${base}/${encodeURIComponent(id)}/candidates`;
  const clarificationsPath=`${base}/${encodeURIComponent(id)}`;
  const query=useApiQuery(()=>request<Page<Candidate>>(`${path}?offset=${offset}&limit=25&view=${view}`),[path,offset,waiting,view]);
  if(!query.data)return <p role="status">{query.error||'Загрузка уточнений…'}</p>;
  const {items,total}=query.data;
  const names=new Map(items.map(n=>[n.id,n.value]));
  return <div className="space-y-3">
    <div className="flex flex-wrap items-end justify-between gap-3">
      <label className="text-sm">Показать <select className="ml-2 rounded-lg border border-line bg-canvas-soft px-3 py-2 text-ink" value={view} onChange={e=>{setOffset(0);setView(e.target.value);}}>
        <option value="review">Требуют проверки</option><option value="applied">Применённые и подтверждённые</option>
        <option value="all">Все распознанные значения</option>
      </select></label>
      <p className="text-sm text-muted">Найдено: {total}</p>
    </div>
    {!total&&<p>{view==='all'?'Нет распознанных значений. Исходная книга сохранена.':view==='review'?'Нет значений, требующих проверки.':'Нет записей по этому фильтру.'}</p>}
    {items.map(n=>{
      const evidenceRow=Number(n.evidence.address.match(/\d+$/)?.[0]);
      const evidenceColumn=cellColumn(n.evidence.address);
      return <article key={n.id} className="space-y-2 rounded-xl border border-line p-3 [overflow-wrap:anywhere]">
      <p className="text-sm text-muted">{kinds[n.kind]??n.kind} · {n.evidence.sheet}!{n.evidence.address}</p>
      <strong className="break-words">{n.value}</strong>
      {n.calendar_issue&&<div className="space-y-2 text-sm">
        <p>{n.calendar_issue}. Работа сохранена вне графика.</p>
        <button type="button" className="text-accent underline" onClick={()=>onOpenRow(evidenceRow,n.evidence.sheet,evidenceColumn)}>Открыть строку в таблице</button>
      </div>}
      {calendar&&Number.isFinite(evidenceRow)&&evidenceRow>0&&<RowClarification calendar={calendar} path={clarificationsPath}
        row={evidenceRow} sheet={n.evidence.sheet} onResolved={onClarified}/>}
      {n.effect&&effects[n.effect]&&<p>{effects[n.effect]}</p>}
      {n.reason&&<p>{reasons[n.reason]}</p>}
      {Object.entries(n.attributes??{}).map(([field,ref])=>
        <p key={field} className="break-words">{fieldLabels[field]??kinds[field]??field}: {ref.text} · {ref.sheet}!{ref.address}</p>)}
      {n.registry?.equipment_id&&['create','support','fill_serial'].includes(n.effect??'')&&
        <Link className="text-accent underline" to={`/equipment/${n.registry.equipment_id}`}>Открыть оборудование</Link>}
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
    </article>})}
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
    {!confirm?<Button variant="secondary" onClick={()=>setConfirm(true)}>{running?'Остановить анализ':'Отменить импорт'}</Button>:<>
      <p>{running?'Остановить обработку этого файла? Уже отправленные внешние запросы могут быть оплачены.': 
        'Отозвать изменения этого импорта? Новые записи без зависимостей будут выведены из использования. Ручные правки и история сохранятся.'}</p>
      <Button disabled={busy} onClick={()=>void submit()}>{running?'Подтвердить остановку':'Подтвердить отмену импорта'}</Button>
      <Button variant="ghost" disabled={busy} onClick={()=>setConfirm(false)}>Назад</Button>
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
  const localOnly=run.error_code==='EXTERNAL_OUTCOME_UNKNOWN';
  async function retry(){
    if(busy)return;
    setBusy(true);fail('');
    key.current ||= crypto.randomUUID();
    try{
      const body=localOnly?{request_id:key.current,book_id:run.book_id,version:run.version,
        source_sha256:run.source_sha256,include_analysis:true,external_consent:false}:
        {expected_revision:run.revision,request_id:key.current,external_consent:consent};
      const result=await request<Run>(localOnly?`${base}/existing`:`${base}/${run.analysis_id}/retry`,
        {method:'POST',body:JSON.stringify(body)});
      setParams(previous=>{
        const next=new URLSearchParams(previous);
        next.set('mode','documents');
        next.set('analysis',result.analysis_id);
        next.delete('tab');next.delete('trainingVersion');
        return next;
      });
      onChanged();
    }catch(e){fail(message(e));setBusy(false);}
  }
  if(localOnly)return run.book_id&&run.source_sha256?<div className="space-y-2 text-sm">
    <p>Можно заново разобрать версию {run.version} без отправки в GigaChat и без оплаты. Предыдущие результаты останутся в истории.</p>
    <Button disabled={busy} onClick={()=>void retry()}>{busy?'Запускаем разбор…':'Разобрать локально'}</Button>
    {error&&<p role="alert">{error}</p>}
  </div>:null;
  return <details className="rounded-xl border border-line p-3 text-sm">
    <summary className="cursor-pointer font-semibold">Повторить анализ</summary>
    <p className="my-2">Создастся новый анализ. Сохранённые версии плана останутся прежними.</p>
    {run.external_consent&&<label className="mb-3 block"><input type="checkbox" checked={consent} disabled={busy}
      onChange={e=>allow(e.target.checked)}/> Разрешаю повторно передать одобренные технические ячейки в GigaChat. Запросы без кеша могут быть платными.</label>}
    <Button disabled={busy||!!run.external_consent&&!consent} onClick={()=>void retry()}>Начать повторный анализ</Button>
    {error&&<p role="alert">{error}</p>}
  </details>;
}

function progressValue(run:Run){
  const p=run.manifest.progress;
  const max=p?.steps||p?.total||1;
  const value=p?.done??p?.finished??0;
  return {max,value,percent:Math.floor(100*value/max)};
}

function BackgroundStatus({run}:{run:Run}){
  const {progress:p,dispatch_pending:waiting,sent_at:sent}=run.manifest;
  if(!['queued','running'].includes(run.state))return null;
  const {max,value,percent}=progressValue(run);
  const seconds=sent?Math.max(0,Math.floor((Date.parse(run.updated_at??sent)-Date.parse(sent))/1000)):0;
  const stages:Record<string,string>={request:'Готовим запрос',verify:'Проверяем ответ',match:'Сопоставляем данные',save:'Сохраняем результат'};
  const label=run.state==='queued'?'В очереди':waiting?'Ждём ответ GigaChat':
    stages[p?.stage??'']??(p?.total?'Проверяем данные':'Читаем книгу');
  return <div className="space-y-2 rounded-xl border border-line bg-accent/5 p-4 text-sm">
    <div className="flex items-center justify-between gap-2">
      <strong role="status">{label}</strong>
      <strong className="text-lg tabular-nums text-accent">{percent}%</strong>
    </div>
    <progress className="block h-2 w-full overflow-hidden rounded-full appearance-none bg-white/10 [&::-webkit-progress-bar]:bg-transparent [&::-webkit-progress-value]:bg-accent [&::-moz-progress-bar]:bg-accent" aria-label="Выполнено этапов анализа" value={value} max={max}/>
    <div className="flex flex-wrap justify-between gap-2 text-muted tabular-nums">
      {p?.steps&&<span>Этапов завершено: {value} из {max}</span>}
      {waiting&&sent&&<span>Ожидание: {Math.floor(seconds/60)}:{String(seconds%60).padStart(2,'0')}</span>}
    </div>
    {!!p?.cells&&<p className="text-muted">Проверено ячеек: {p.checked??0} из {p.cells} · Частей: {p.finished} из {p.total}</p>}
    {waiting&&<p className="text-muted">Процент обновится после ответа. Можно закрыть страницу.</p>}
  </div>;
}

function formatMinutes(minutes:number|null|undefined){
  if(minutes===null||minutes===undefined)return 'Длительность не указана';
  return minutes<60?`${Math.round(minutes)} мин`:`${(minutes/60).toLocaleString('ru-RU',{maximumFractionDigits:2})} ч`;
}

const categoryNames:Record<string,string>={round:'Обход',inspection:'Осмотр и контроль',measurement:'Измерение',
  testing:'Проверка действия',service:'Обслуживание',repair:'Устранение неисправностей',records:'Документация',other:'Прочее'};
const assignmentNames:Record<string,string>={blocked:'Назначение недоступно',needs_plan:'Нужен расчёт плана',
  needs_release:'Назначение после выпуска',needs_roster:'Нужна смена',available:'Можно назначить исполнителя',assigned:'Исполнитель назначен'};

function WorksTab({calendar,meaning,notice,onSwitchTab,onOpenRow,analysisPath,onClarified,onPreparePlan,prepareBusy,prepareError}:{calendar:Calendar|null;source?:Run;meaning?:Run['manifest']['engineering'];notice?:string;onSwitchTab:(tab:string)=>void;onOpenRow:(row:number,sheet?:string,column?:string)=>void;analysisPath:string;onClarified:()=>void;onPreparePlan:()=>void;prepareBusy:boolean;prepareError:string}){
  const [showAllTasks,setShowAllTasks]=useState(false);
  const [showAllExcluded,setShowAllExcluded]=useState(false);
  if(!calendar)return <div className="space-y-3 rounded-xl border border-line p-4">
    <h3 className="font-semibold">Работы из документа</h3>
    <p className="text-sm text-muted">{notice||'В документе не найдены строки графика с явными днями, видом ТО и длительностью.'}</p>
    <p className="text-sm text-muted">Файл сохранён. Можно открыть исходную таблицу, проверить распознанные значения или уточнить документ.</p>
    <Button variant="secondary" onClick={()=>onSwitchTab('excel')}>Открыть исходную таблицу</Button>
  </div>;
  const tasks=calendar.tasks??[];
  function composition(work:Calendar['tasks'][number]){
    if(!meaning?.categories)return null;
    const category=categoryNames[work.category??meaning.categories[work.row]];
    const points=work.point_rows??meaning.points?.[work.row];
    return <div className="text-sm text-muted">
      <p>{category?`${work.category_source==='title'?'По названию':'GigaChat'} · ${category}`:'Вид работы требует уточнения'}</p>
      {work.parts?.length>1&&<details>
        <summary className="cursor-pointer text-accent">{points?`Точки обслуживания: ${points.length}${work.point_source==='source'?' · по строкам Excel':''}`:'Уточнить состав работы'}</summary>
        <ol>{work.parts.slice(1).map(part=><li key={part.row}>
          <button type="button" className="py-1 text-left hover:underline" onClick={()=>onOpenRow(part.row,calendar?.source)}>
            {part.row} · {points?(points.includes(part.row)?'Точка':'Действие'):'Строка'} · {part.title}
          </button>
        </li>)}</ol>
      </details>}
    </div>;
  }
  const excluded=calendar.excluded??[];
  const hasCalendar=!!calendar.source&&!!calendar.days?.length&&tasks.length>0;
  const markedUnknown=excluded.filter(o=>o.marks?.length&&o.windows?.length&&!o.minutes).length;
  const hasSourceCalendar=!!calendar.source&&!!calendar.days?.length&&(tasks.length>0||markedUnknown>0);
  const total=calendar.count??tasks.length;
  const visibleTasks=showAllTasks?tasks:tasks.slice(0,50);
  const other=excluded.filter(o=>!calendar.fields||!o.issues||o.sheet&&o.sheet!==calendar.source);
  const visibleExcluded=showAllExcluded?other:other.slice(0,20);
  return <div role="region" aria-label="Работы из документа" className="space-y-5">
    <section className="space-y-3 rounded-2xl border border-line p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="space-y-1">
          <h3 className="text-base font-semibold">Работы из документа</h3>
          <p className="text-sm text-muted">{calendar.system||'Система не определена'}{calendar.source?` · лист «${calendar.source}»`:''}</p>
        </div>
        {hasSourceCalendar&&<Button disabled={prepareBusy} onClick={()=>hasCalendar?onPreparePlan():onSwitchTab('plan')}>
          {prepareBusy?'Готовим график…':hasCalendar?'Подготовить график':'Открыть исходный календарь'}
        </Button>}
      </div>
      {prepareError&&<p role="alert" className="text-sm text-rose-300">{prepareError}</p>}
      {hasCalendar?<p className="text-sm text-muted" role="status">
        По отметкам книги: комплексов в графике — <strong className="text-ink">{tasks.length}</strong>, выполнений — <strong className="text-ink">{total}</strong>,
        нагрузка — <strong className="text-ink">{formatMinutes(Number(calendar.minutes))}</strong>, вне графика — <strong className="text-ink">{excluded.length}</strong>.
        Это предварительная оценка по исходным отметкам, а не утверждённые регламенты.
      </p>:hasSourceCalendar?<p className="text-sm text-muted" role="status">
        Исходный календарь отметок сохранён: работ с отметками без длительности — <strong className="text-ink">{markedUnknown}</strong>,
        всего записей — <strong className="text-ink">{tasks.length+excluded.length}</strong>.
        Расчёт по сменам не сформирован, пока длительность не указана; исходные отметки не потеряны.
      </p>:<p className="text-sm text-muted" role="status">
        Работы сохранены списком: календарь по дням не сформирован. Записей — <strong className="text-ink">{tasks.length+excluded.length}</strong>.
      </p>}
      {!!calendar.other_tables?.length&&<p className="text-sm text-muted">
        Дополнительно распознаны таблицы: {calendar.other_tables.map(t=>`лист «${t.sheet}» · ${t.type==='annual'?'годовой график':'таблица'} · работ ${t.operations}`).join('; ')}.
      </p>}
    </section>

    {tasks.length>0&&<section className="space-y-2">
      <h3 className="font-semibold">Готово к планированию · {tasks.length}</h3>
      <div className="divide-y divide-line rounded-2xl border border-line">
        {visibleTasks.map(task=>{
          const sheet=calendar.source??'';
          return <article key={`${sheet}:${task.row}`} className="space-y-1 p-4 [overflow-wrap:anywhere]">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <strong className="text-sm">{task.title||'Название не определено'}</strong>
              <span className="rounded-md bg-accent/10 px-2 py-0.5 text-xs font-medium text-accent">В графике</span>
            </div>
            {task.section&&<p className="text-xs text-muted">{task.section}</p>}
            {composition(task)}
            <p className="text-sm text-ink-soft">{task.kind||'Вид ТО не указан'} · {task.frequency||'Периодичность не указана'} · {formatMinutes(task.minutes)}{task.crew?` · исполнителей: ${task.crew}`:''}</p>
            {task.duration_estimate?.explanation&&<p className="text-xs text-sky-200">
              {task.duration_estimate.explanation}{task.duration_estimate.has_conflict?' Есть расхождение с другим источником.':''}
            </p>}
            {task.norm_scope&&<p className="text-xs text-muted">
              Область норматива: {task.norm_scope==='per_crew'?'на бригаду':task.norm_scope==='per_executor'?'на исполнителя':'на выполнение'}
              {task.labor_minutes?` · трудоёмкость ${task.labor_minutes} чел.-мин`:''}.
            </p>}
            {task.readiness&&<p className="text-xs text-muted">{assignmentNames[task.readiness.assignment]} · {task.readiness.released?'Наряд выпущен':task.readiness.release?'Готово к выпуску':'Выпуск недоступен'}</p>}
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
              <span>Источник: {sheet||'книга'} · строка {task.row}{task.source?` · ${task.source}`:''}</span>
              <button type="button" className="font-medium text-accent underline" onClick={()=>onOpenRow(task.row,sheet,cellColumn(task.title_cell))}>Открыть строку в таблице</button>
            </div>
            <RowClarification calendar={calendar} path={analysisPath} row={task.row} sheet={sheet} onResolved={onClarified}/>
          </article>;
        })}
      </div>
      {tasks.length>50&&!showAllTasks&&<Button variant="secondary" onClick={()=>setShowAllTasks(true)}>Показать все работы · осталось {tasks.length-50}</Button>}
    </section>}

    {other.length>0&&<section className="space-y-2">
      <h3 className="font-semibold">Требуется уточнить календарную привязку · {other.length}</h3>
      <div className="divide-y divide-line rounded-2xl border border-line">
        {visibleExcluded.map((row,index)=><article key={`${row.sheet??calendar.source}:${row.row}:${index}`} className="space-y-1 p-4 [overflow-wrap:anywhere]">
          <strong className="text-sm">{row.title||'Название не определено'}</strong>
          {meaning?.categories&&<p className="text-sm text-muted">{categoryNames[row.category??meaning.categories[row.row]]||'Вид работы требует уточнения'}</p>}
          {row.section&&<p className="text-xs text-muted">{row.section}</p>}
          <p className="text-sm text-ink-soft">{[row.kind||'Вид ТО не указан',row.frequency||'Периодичность не указана',row.minutes?formatMinutes(row.minutes):'Длительность не указана'].join(' · ')}</p>
          {row.duration_estimate?.explanation&&<p className="text-xs text-sky-200">
            {row.duration_estimate.explanation}{!row.duration_estimate.auto_applied?' Оценка не применена автоматически.':''}
          </p>}
          {row.reason&&<p className="text-sm text-amber-200">{row.reason}</p>}
          <button type="button" className="text-sm text-accent underline" onClick={()=>onOpenRow(row.row,row.sheet??calendar.source,cellColumn(row.title_cell))}>Открыть строку {row.row} в таблице</button>
          <RowClarification calendar={calendar} path={analysisPath} row={row.row} sheet={row.sheet??calendar.source} onResolved={onClarified}/>
          {!!row.month_marks?.length&&<details className="text-sm text-muted">
            <summary className="cursor-pointer">Значения по предполагаемым месяцам · {row.month_marks.length}</summary>
            <ul>{row.month_marks.map(mark=><li key={mark.cell}>
              {new Date(2000,mark.month-1,1).toLocaleString('ru-RU',{month:'long'})}: {mark.value} ({mark.cell})
            </li>)}</ul>
          </details>}
          <p className="text-xs text-muted">Источник: {row.sheet??calendar.source??'книга'} · строка {row.row}</p>
        </article>)}
      </div>
      {other.length>visibleExcluded.length&&<Button variant="secondary" onClick={()=>setShowAllExcluded(true)}>Показать все · осталось {other.length-visibleExcluded.length}</Button>}
    </section>}
  </div>;
}

function PlanTab({calendar,id,bookId,bookVersion,onScenarioChanged,onSynced}:{
  calendar:Calendar|null;id:string;bookId?:string|null;bookVersion?:number;
  onScenarioChanged:()=>void;
  onSynced?:(nextAnalysisId:string,newVersion:number,sheet:string,openPlan?:boolean)=>void;
}){
  const usable=!!calendar&&!!calendar.source&&!!calendar.days?.length&&(calendar.tasks?.length??0)>0;
  const hasSourceMarks=!!calendar?.excluded?.some(o=>o.marks?.length&&o.windows?.length&&!o.minutes);
  const analysisPath=`${base}/${encodeURIComponent(id)}`;
  if(!usable)return <div className="space-y-3">
    <div className="space-y-3 rounded-xl border border-line p-4">
      <h3 className="font-semibold">{hasSourceMarks?'Исходный календарь отметок':'График по документу'}</h3>
      {hasSourceMarks?<p className="text-sm text-muted" role="status">
        Отметки книги сохранены и показаны выше. Для расчёта по сменам не хватает длительности или других обязательных данных;
        система не подставляет фиктивные значения. Длительность можно указать на вкладке «Работы».
      </p>:<>
        <p className="text-sm text-muted">{calendar?.review?.[0]||'В этом документе не найден календарь по дням и сменам. Сначала проверьте список работ и замечания к разбору.'}</p>
        <p className="text-sm text-muted">Чтобы построить график, нужны работы с видом ТО, периодичностью, длительностью, явными днями месяца и сменами. Файл можно дополнить или исправить в исходной таблице.</p>
      </>}
    </div>
  </div>;
  return <div className="space-y-4">
    <TrainingBoard source={calendar} works={<WorkList plan={calendar}/>} path={analysisPath+"/training-plan"} bookId={bookId} bookVersion={bookVersion} onScenarioChanged={onScenarioChanged} onSynced={onSynced}/>
  </div>;
}

function AnalysisResult({id,timezone,onChanged,onRequestDelete}:{id:string;timezone?:string;onChanged:()=>void;onRequestDelete?:(run:Run)=>void}){
  const {profile}=useSession();
  const [params,setParams]=useSearchParams();
  const [opened,remember]=useState({plan:false,excel:false});
  const [showTable,setShowTable]=useState(false);
  const [calendarRefresh,setCalendarRefresh]=useState(0);
  const [prepareBusy,setPrepareBusy]=useState(false);
  const [prepareError,setPrepareError]=useState('');
  const onClarified=()=>{setCalendarRefresh(n=>n+1);};
  async function preparePlan(){
    if(prepareBusy)return;
    setPrepareBusy(true);setPrepareError('');
    try{
      const current=await request<{revision:number;state:string}>(`${base}/${encodeURIComponent(id)}/training-plan`);
      if(current.revision>0){switchTab('plan');return;}
      await request(`${base}/${encodeURIComponent(id)}/training-plan`,{method:'POST',body:JSON.stringify({
        action:'calculate',expected_revision:0,request_id:crypto.randomUUID(),
      })});
      setCalendarRefresh(n=>n+1);onChanged();switchTab('plan');
    }catch(e){setPrepareError(message(e));}finally{setPrepareBusy(false);}
  }
  const runQuery=useApiQuery(()=>request<Run>(`${base}/${encodeURIComponent(id)}`),[id],run=>pending(run),
    undefined,{pollMs:1000,retainOnUnavailable:true});
  const run=runQuery.data;
  const calendarQuery=useApiQuery<CalendarResponse>(()=>{
    if(!run)return Promise.resolve({calendar:null});
    if(run.error_code==='ACCESS_REVOKED'||run.error_code==='INVALID_SOURCE'||run.manifest.undone)return Promise.resolve({calendar:null});
    return request<{calendar:Calendar|null}>(`${base}/${encodeURIComponent(id)}/source-calendar`)
      .catch(error=>({calendar:null,notice:message(error)}));
  },[id,run?.state,run?.revision,run?.manifest?.undone,run?.error_code,params.get('trainingVersion'),calendarRefresh]);
  const [lastCalendar,rememberCalendar]=useState<CalendarResponse>();
  useEffect(()=>{if(calendarQuery.data)rememberCalendar(calendarQuery.data);},[calendarQuery.data]);
  const result=calendarQuery.data??(calendarQuery.status==='loading'&&run&&!run.error_code&&!run.manifest.undone?lastCalendar:undefined);
  const mayEditWorkbook=hasPermission(profile,'edit_source_workbook');
  const excelSheet=params.get('sheet')??'';
  const excelRow=Number(params.get('excelRow'))||null;
  const excelColumn=(params.get('excelColumn')??'').toUpperCase();
  const excelNonce=params.get('excelNonce')??'';
  const excelHint=params.get('excelHint')??'';
  const excelMode=params.get('excelMode')==='norm'?'norm':'move';
  const excelFromDay=Number(params.get('excelFromDay'))||0;
  const excelToDay=Number(params.get('excelToDay'))||0;
  const excelPartRows=(params.get('excelPartRows')??'').split(',').map(Number).filter(n=>Number.isFinite(n)&&n>0);
  const excelTargetMin=Number(params.get('excelTargetMin'))||0;
  const excelCurrentMin=Number(params.get('excelCurrentMin'))||0;
  const excelAutoFix=excelRow?(
    (excelMode==='move'&&excelFromDay&&excelToDay)
      ? {mode:'move' as const,row:excelRow,fromDay:excelFromDay,toDay:excelToDay,
          title:params.get('excelTitle')??`Строка №${excelRow}`,fromPct:Number(params.get('excelFromPct'))||undefined,
          afterPct:Number(params.get('excelAfterPct'))||undefined}
      : (excelMode==='norm'&&excelFromDay&&excelTargetMin)
        ? {mode:'norm' as const,row:excelRow,day:excelFromDay,partRows:excelPartRows,currentMin:excelCurrentMin,
            targetMin:excelTargetMin,title:params.get('excelTitle')??`Строка №${excelRow}`,
            fromPct:Number(params.get('excelFromPct'))||undefined,afterPct:Number(params.get('excelAfterPct'))||undefined}
        : null
  ):null;
  if(!run){
    return <section className="space-y-4" aria-label="Документ"><p role="status">{runQuery.error||'Загрузка результата…'}</p>
      {runQuery.error&&<Button variant="secondary" onClick={()=>onChanged()}>Повторить</Button>}</section>;
  }
  const m=run.manifest;
  const tabParam=params.get('tab');
  const activeTab=(['works','plan','review','excel','history'].includes(tabParam??'')
    ? tabParam : params.get('excelRow')?'excel':params.has('trainingVersion')?'plan':'works') as 'works'|'plan'|'review'|'excel'|'history';
  const clearExcelParams=(p:URLSearchParams)=>{
    for(const key of ['excelRow','excelColumn','excelNonce','excelHint','excelMode','excelFromDay','excelToDay','excelPartRows',
      'excelTargetMin','excelCurrentMin','excelTitle','excelFromPct','excelAfterPct'])p.delete(key);
  };
  const switchTab=(next:string)=>{
    if(activeTab==='plan'||activeTab==='excel')remember(previous=>({...previous,[activeTab]:true}));
    setParams(prev=>{
      const p=new URLSearchParams(prev);
      if(next==='works'&&!p.has('trainingVersion'))p.delete('tab');else p.set('tab',next);
      if(next!=='excel')clearExcelParams(p);
      return p;
    });
  };
  const dismissExcelHint=()=>{
    setParams(prev=>{const p=new URLSearchParams(prev);clearExcelParams(p);return p;});
  };
  const openExcelRow=(row:number,sheet?:string,column?:string)=>{
    setParams(prev=>{
      const p=new URLSearchParams(prev);
      p.set('tab','excel');
      clearExcelParams(p);
      p.set('excelRow',String(row));
      p.set('excelNonce',crypto.randomUUID());
      if(sheet)p.set('sheet',sheet);else p.delete('sheet');
      const cell=cellColumn(column);
      if(cell)p.set('excelColumn',cell);else p.delete('excelColumn');
      return p;
    });
  };
  const backToDocuments=()=>{
    setParams(prev=>{
      const p=new URLSearchParams(prev);
      p.delete('analysis');p.delete('tab');p.delete('trainingVersion');
      clearExcelParams(p);
      return p;
    });
  };
  const reviewCount=m.registry_review??0;
  const conflicts=m.registry_conflicts??0;
  const error=errorText(run.error_code);
  return <section className="min-w-0 space-y-4" aria-label="Документ">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <button type="button" className="text-sm font-medium text-accent underline" onClick={backToDocuments}>← Все документы</button>
      <div className="flex flex-wrap items-center gap-2">
        {profile?.role==='chief_engineer'&&run.deletable===true&&onRequestDelete&&
          <Button type="button" size="sm" variant="danger" onClick={()=>onRequestDelete(run)}>Удалить документ</Button>}
        <span className={`rounded-md px-2.5 py-1 text-xs font-semibold ${stateTone[run.state]??stateTone.queued}`} role="status">
          {states[run.state]??run.state}
        </span>
      </div>
    </div>
    <header className="space-y-1">
      <h3 className="break-words text-xl font-semibold">{run.filename} <span className="text-base font-normal text-muted">· версия {run.version}</span></h3>
      <p className="text-sm text-muted">
        {run.training_revision?`План v${run.training_revision} · ${sessionStates[run.training_state??'draft']??sessionStates.draft}`:''}
        {run.training_revision?' · ':''}{run.created_at?new Date(run.created_at).toLocaleString('ru-RU'):''}
      </p>
    </header>
    {error&&<Callout tone={run.error_code==='EXTERNAL_OUTCOME_UNKNOWN'?'warning':'danger'}>{error}</Callout>}
    {m.undone&&<Callout tone="warning">Импорт отменён. Исходная книга и история сохранены.</Callout>}
    {run.state==='cancelled'&&!m.undone&&<Callout>Анализ остановлен. Сохранённые ранее версии плана остаются доступными.</Callout>}
    <BackgroundStatus run={run}/>
    {['queued','running'].includes(run.state)&&<ImportActions run={run} key={run.revision} onChanged={onChanged}/>}
    {m.progress?.stage==='complete'&&!m.undone&&<p className="text-sm text-muted">Анализ завершён · 100% этапов выполнено</p>}
    {m.engineering&&!m.undone&&<details className="text-xs text-muted">
      <summary className="cursor-pointer hover:text-ink">Сводка автоматического разбора</summary>
      <div className="mt-1.5 space-y-1">
        <p>Извлечено напрямую: {m.engineering.entities}. Строк по правилам: {m.engineering.rows} · правил: {m.engineering.rules}. Неоднозначностей: {m.engineering.ambiguities}.</p>
        <p>Разрешённых ячеек в контексте: {m.engineering.context_cells}. Предложено связей: {m.relation_count??0}.</p>
        {!!m.engineering.local_facts&&<p>Дополнительно подтверждено по столбцам Excel: {m.engineering.local_facts}.</p>}
        {!!m.engineering.rejected_links&&<p>Связей без подтверждения в строке работы: {m.engineering.rejected_links}. Они исключены из результата.</p>}
      </div>
    </details>}
    {m.engineering&&!m.undone&&!!m.engineering.rejected&&<Callout tone="warning">Отклонено предложений: {m.engineering.rejected}. Автоматическое применение результатов ИИ остановлено. Сверьте данные с исходной таблицей.</Callout>}
    {!m.undone&&!!(m.created_equipment||m.updated_equipment||m.unchanged_equipment)&&<p className="text-sm">
      Оборудование: добавлено — {m.created_equipment??0}, дополнено — {m.updated_equipment??0}, без изменений — {m.unchanged_equipment??0}.{' '}
      <Link className="text-accent underline" to="/equipment">Открыть реестр</Link>
    </p>}
    {!pending(run)&&!m.undone&&((m.blocks_total??0)>(m.blocks_finished??0))&&
      <Callout tone="warning">Часть документа требует проверки. Сверьте найденные данные с исходной таблицей.</Callout>}
    {!pending(run)&&!m.undone&&((m.registry_conflicts??0)+(m.registry_review??0)+(m.registry_waiting??0))>0&&
      <Callout tone="warning">Найдено расхождений: {conflicts}. Требуют проверки: {reviewCount}. Ожидают данных: {m.registry_waiting??0}.</Callout>}
    {!m.undone&&!pending(run)&&(run.state==='failed'||run.state==='cancelled'||m.blocks_total!==m.blocks_finished)&&
      <RetryAnalysis key={run.revision} run={run} onChanged={onChanged}/>}
    <div role="tablist" aria-label="Разделы документа" className="flex flex-wrap gap-1.5 rounded-xl border border-line/70 bg-surface p-1">
      {(()=>{
        const openClarifications=(result?.calendar?.clarifications??[]).filter(c=>!['confirmed','deferred','inherited'].includes(c.status??'open')).length;
        return ([
          ['works','Работы'],
          ['plan','График'],
          ['review',openClarifications>0?`Проверка (${openClarifications})`:'Проверка'],
          ['excel','Исходная таблица'],
          ['history','История'],
        ] as const).map(([key,label])=>
          <button key={key} type="button" role="tab" aria-selected={activeTab===key} onClick={()=>switchTab(key)}
            className={`rounded-lg px-3 py-2 text-sm font-medium transition duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${activeTab===key?'border border-accent/40 bg-accent/15 text-accent':'border border-transparent text-muted hover:text-ink'}`}>
            {label}
          </button>);
      })()}
    </div>

    {activeTab==='works'&&result?.calendar&&<details className="min-w-0 rounded-xl border border-line p-3" open={showTable} onToggle={event=>setShowTable(event.currentTarget.open)}>
      <summary className="cursor-pointer text-accent">Сводная таблица операций</summary>
      {showTable&&<Suspense fallback={<p>Загрузка таблицы…</p>}><DocumentImportReview plan={result.calendar} filename={run.filename} version={run.version}
        createdAt={run.created_at} provider={m.provider} createdEquipment={m.created_equipment} onBackToLibrary={backToDocuments}
        onOpenExcel={(row,sheet,column)=>row?openExcelRow(row,sheet,column):switchTab('excel')} onOpenPlanning={()=>switchTab('plan')}/></Suspense>}
    </details>}
    <div hidden={activeTab!=='works'} inert={activeTab!=='works'}>{pending(run)&&!result
      ? <p role="status">Читаем локальный результат…</p>
      : <WorksTab calendar={result?.calendar??null} source={mayEditWorkbook&&!pending(run)&&!m.undone?run:undefined} meaning={m.engineering} notice={result?.notice} onSwitchTab={switchTab} onOpenRow={openExcelRow} analysisPath={`${base}/${encodeURIComponent(id)}`} onClarified={onClarified} onPreparePlan={()=>void preparePlan()} prepareBusy={prepareBusy} prepareError={prepareError}/>}</div>

    {(activeTab==='plan'||opened.plan)&&<div hidden={activeTab!=='plan'} inert={activeTab!=='plan'}>{pending(run)&&!result
      ? <p role="status">Читаем график…</p>
      : <PlanTab calendar={result?.calendar??null} id={id} bookId={run.book_id} bookVersion={run.version} onScenarioChanged={onChanged}
          onSynced={(nextAnalysisId,_newVersion,_sheet,openPlan)=>{
            setParams(prev=>{
              const p=new URLSearchParams(prev);
              p.set('mode','documents');p.set('analysis',nextAnalysisId);
              if(openPlan){p.set('tab','plan');clearExcelParams(p);}
              p.delete('trainingVersion');
              return p;
            });
            onChanged();
          }}/>}</div>}

    {activeTab==='review'&&<div className="space-y-3">
      {calendarQuery.data?.calendar?.review?.filter(note=>note.includes('требует подтверждения')||note.includes('интервалы отличаются')).map(note=>
        <p key={note} className="text-sm text-amber-200">{note}</p>)}
      {calendarQuery.data?.calendar&&<ClarificationsPanel calendar={calendarQuery.data.calendar} path={`${base}/${encodeURIComponent(id)}`} onResolved={onClarified} onOpenPlan={()=>switchTab('plan')}/>}
      <Candidates id={id} waiting={pending(run)} calendar={calendarQuery.data?.calendar??null} onClarified={onClarified} onOpenRow={openExcelRow}/>
    </div>}

    {(activeTab==='excel'||opened.excel)&&<div hidden={activeTab!=='excel'} inert={activeTab!=='excel'}>{run.book_id?
      <AnalysisExcelEditor bookId={run.book_id} version={run.version} initialSheet={excelSheet} focusRow={excelRow}
        focusColumn={excelColumn} focusNonce={excelNonce} focusHint={excelHint} autoFix={excelAutoFix} onDismissHint={dismissExcelHint} mayEdit={mayEditWorkbook}
        onOpenPlan={()=>switchTab('plan')}
        onSynced={(nextAnalysisId,_newVersion,sheet,openPlan)=>{
          setParams(prev=>{
            const p=new URLSearchParams(prev);
            p.set('mode','documents');p.set('analysis',nextAnalysisId);
            if(openPlan){p.set('tab','plan');clearExcelParams(p);}else{p.set('tab','excel');if(sheet)p.set('sheet',sheet);}
            p.delete('trainingVersion');
            return p;
          });
          onChanged();
        }}/> :
      <p>Исходная книга недоступна для этого документа.</p>}</div>}

    {activeTab==='history'&&<div className="space-y-4">
      {run.book_id&&<BookHistory key={run.book_id} book={run.book_id} current={run.analysis_id}/>}
      <section className="space-y-2 rounded-2xl border border-line p-4 text-sm">
        <h3 className="font-semibold">Состояние документа</h3>
        <p>Обработано блоков: {m.blocks_finished??0} из {m.blocks_total??0}. {m.provider==='gigachat'?'Внешняя проверка GigaChat':'Локальный разбор'}.</p>
        {m.provider&&<p>Найдено значений: {m.candidate_count??0}. Предложено связей: {m.relation_count??0}. Автоматически привязано строк: {m.linked_rows??0}.</p>}
        {!!(m.school_operations||m.school_created_operations||m.school_system_created||m.created_systems||m.created_equipment||m.updated_equipment)&&
          <p>В модель объекта: систем создано — {(m.school_system_created??0)+(m.created_systems??0)}, шаблонов работ привязано — {m.school_operations??0} (новых — {m.school_created_operations??0}), вне графика — {m.school_excluded??0}.</p>}
        {run.error_code&&<p className="text-muted">Код ошибки: {run.error_code}</p>}
        {!pending(run)&&<ImportActions run={run} key={run.revision} onChanged={onChanged}/>}
      </section>
      {timezone&&!pending(run)&&!m.undone&&<details className="rounded-xl border border-line p-3">
        <summary className="cursor-pointer font-semibold">Дополнительно: расчёт по утверждённым регламентам</summary>
        <div className="mt-3"><Suspense fallback={<p>Загрузка подготовки…</p>}><DocumentMonth path={`${base}/${encodeURIComponent(id)}`} timezone={timezone}/></Suspense></div>
      </details>}
    </div>}
  </section>;
}

export default function DocumentAnalysis({timezone}:{timezone?:string;school?:boolean}){
  const {profile}=useSession();
  const [params,setParams]=useSearchParams();
  const selected=params.get('analysis')??'';
  const [offset,setOffset]=useState(0);
  const [uploadOpen,setUploadOpen]=useState(!selected);
  const [files,setFiles]=useState<File[]>([]);
  const [fingerprints,setFingerprints]=useState<{files:File[];values:string[]|null}>();
  const [processing,setExternal]=useState<boolean>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [refresh,setRefresh]=useState(0);
  const [deleteTarget,setDeleteTarget]=useState<Run|null>(null);
  const [deletePassword,setDeletePassword]=useState('');
  const [deleteAck,setDeleteAck]=useState(false);
  const [deleteBusy,setDeleteBusy]=useState(false);
  const [deleteChecking,setDeleteChecking]=useState(false);
  const [deleteError,setDeleteError]=useState('');
  const [deleteNotice,setDeleteNotice]=useState('');
  const deleteKeys=useRef<Record<string,string>>({});
  const key=useRef('');
  const mounted=useRef(false);
  useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false;};},[]);
  useEffect(()=>{setUploadOpen(!selected);},[selected]);
  const runs=useApiQuery(()=>request<Page<Run>&{external_available:boolean;external_release_sha256:string[];external_release_all?:boolean}>(`${base}?group_books=true&offset=${offset}`),
    [profile?.siteId,offset,refresh,selected!==''?0:1],page=>page.items.some(pending));
  const releases=runs.data?.external_release_sha256??[];
  const releaseAll=runs.data?.external_release_all===true;
  const checked=fingerprints?.files===files?fingerprints.values:undefined;
  const canSend=!!runs.data?.external_available&&!!checked?.length&&(releaseAll||checked.every(checksum=>releases.includes(checksum)));
  const external=processing??canSend;
  const checking=!!profile?.trainingSite&&processing===undefined&&files.length>0&&!runs.error&&
    (!runs.data||(runs.data.external_available&&checked===undefined));
  useEffect(()=>{
    if(!files.length)return;
    let active=true;
    Promise.all(files.map(async file=>{
      const digest=await crypto.subtle.digest('SHA-256',await file.arrayBuffer());
      return Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');
    })).then(values=>{if(active)setFingerprints({files,values});},
      ()=>{if(active)setFingerprints({files,values:null});});
    return ()=>{active=false;};
  },[files]);
  function choose(list:FileList|null){
    if(busy)return;
    const next=Array.from(list??[]);
    key.current='';setExternal(undefined);
    const invalid=next.length>10||next.some(f=>!f.name.toLowerCase().endsWith('.xlsx')||f.size>5*1024*1024)
      ||next.reduce((size,f)=>size+f.size,0)>20*1024*1024;
    setError(invalid?'Выберите до 10 файлов .xlsx, до 5 МБ каждый и до 20 МБ всего.': '');
    setFiles(invalid?[]:next);
  }
  async function requestDelete(run:Run){
    if(deleteBusy||deleteChecking)return;
    setDeleteNotice('');setDeleteError('');
    setDeleteChecking(true);
    try{
      const fresh=await request<Run>(`${base}/${encodeURIComponent(run.analysis_id)}`);
      if(fresh.deletable===true&&fresh.delete_token)openDelete(fresh);
      else setError('Документ сейчас нельзя удалить: дождитесь завершения анализа или обновите страницу.');
    }catch(failure){setError(message(failure));}
    finally{setDeleteChecking(false);}
  }
  function openDelete(run:Run){
    setDeleteTarget(run);setDeletePassword('');setDeleteAck(false);setDeleteError('');
  }
  function closeDelete(){
    if(deleteBusy)return;
    setDeleteTarget(null);setDeletePassword('');setDeleteAck(false);setDeleteError('');
  }
  async function confirmDelete(event:React.FormEvent<HTMLFormElement>){
    event.preventDefault();
    if(!deleteTarget||deleteBusy||!deletePassword||!deleteAck)return;
    setDeleteBusy(true);setDeleteError('');
    try{
      const id=deleteTarget.analysis_id;
      const key=deleteKeys.current[id]||=crypto.randomUUID();
      await request(`${base}/${encodeURIComponent(id)}/delete`,{method:'POST',body:JSON.stringify({
        request_id:key,expected_revision:deleteTarget.revision,password:deletePassword,acknowledge_permanent:true,delete_token:deleteTarget.delete_token,
      })});
      const removedId=id;
      delete deleteKeys.current[removedId];
      setDeleteTarget(null);setDeletePassword('');setDeleteAck(false);
      setDeleteNotice('Документ и все связанные данные удалены.');
      setRefresh(n=>n+1);
      if(selected===removedId)setParams(previous=>{
        const next=new URLSearchParams(previous);
        next.delete('analysis');next.delete('tab');next.delete('trainingVersion');
        for(const k of ['sheet','excelRow','excelColumn','excelNonce','excelHint','excelMode','excelFromDay','excelToDay','excelPartRows','excelTargetMin','excelCurrentMin','excelTitle','excelFromPct','excelAfterPct'])next.delete(k);
        return next;
      });
    }catch(failure){setDeleteError(message(failure));}finally{setDeleteBusy(false);}
  }
  function selectAnalysis(analysisId:string){
    setParams(previous=>{
      const next=new URLSearchParams(previous);
      next.set('analysis',analysisId);
      next.delete('tab');next.delete('trainingVersion');
      for(const k of ['sheet','excelRow','excelColumn','excelNonce','excelHint','excelMode','excelFromDay','excelToDay','excelPartRows','excelTargetMin','excelCurrentMin','excelTitle','excelFromPct','excelAfterPct'])next.delete(k);
      return next;
    });
    setUploadOpen(false);setFiles([]);setError('');
  }
  async function upload(){
    if(!files.length||busy||checking||(external&&!canSend))return;
    setBusy(true);setError('');
    try{
      const data=new FormData();
      key.current ||= crypto.randomUUID();
      data.set('request_id',key.current);
      data.set('external_consent',String(external));
      files.forEach(file=>data.append('file',file));
      const result=await request<{items:{analysis_id:string}[]}>(base,{method:'POST',body:data});
      if(!mounted.current)return;
      selectAnalysis(result.items[0].analysis_id);
      setRefresh(n=>n+1);setOffset(0);key.current='';setExternal(undefined);
    }catch(e){setError(message(e));}finally{setBusy(false);}
  }
  const uploadForm=(uploadOpen||!selected)&&<section className="space-y-4 rounded-2xl border border-dashed border-line-strong bg-white/[0.02] p-5 sm:p-7"
    onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();choose(e.dataTransfer.files);}}>
    <div className="space-y-1">
      <h3 className="text-base font-semibold">Загрузите книги Excel</h3>
      <p className="text-sm text-muted">Объект: <strong>{profile?.siteName}</strong></p>
      <p className="text-sm text-muted">Одна или несколько книг .xlsx. Система сохранит оригинал, покажет работы и подготовит график по известным сведениям.</p>
      <p className="text-xs text-muted">До 10 файлов, до 5 МБ каждый, до 20 МБ всего.</p>
    </div>
    <div className="flex flex-wrap items-center gap-2">
      <label className="inline-flex cursor-pointer rounded-lg border border-accent px-3 py-2 text-sm font-semibold text-accent focus-within:outline">
        Выбрать файлы Excel<input aria-label="Выбрать файлы Excel" type="file" className="sr-only" accept=".xlsx" multiple disabled={busy}
          onChange={e=>{choose(e.target.files);e.target.value='';}}/></label>
      <span className="text-xs text-muted">или перетащите файлы сюда</span>
    </div>
    {files.length>0&&<ul className="space-y-1">{files.map((file,i)=><li key={`${file.name}:${file.size}:${i}`} className="flex flex-wrap items-center justify-between gap-2 text-sm">
      <span className="break-words font-medium">{file.name} · {Math.ceil(file.size/1024)} КиБ</span>
      {checked&&runs.data&&<span className="text-xs text-muted">
        {releaseAll||releases.includes(checked[i])?'Допуск GigaChat есть':'Нет допуска GigaChat для этой версии на объекте'}
      </span>}
      <Button size="sm" variant="ghost" disabled={busy} onClick={()=>{const next=files.filter((_,at)=>at!==i);setFiles(next);key.current='';if(!next.length)setError('');}}>Убрать</Button>
    </li>)}</ul>}
    <details className="rounded-xl border border-line p-3 text-sm">
      <summary className="cursor-pointer font-medium">Как обработать документ{checking?' · Проверяем допуск':external?' · GigaChat · Возможна оплата':files.length?' · Локально':''}</summary>
      <div className="mt-3 space-y-2">
        <label className="flex items-start gap-2"><input type="radio" name="document-processing" checked={!external} disabled={busy}
          onChange={()=>{key.current='';setExternal(false);}}/><span>Локально, без передачи данных во внешний ИИ. Доступны уже сейчас распознанные работы и поля.</span></label>
        <label className={`flex items-start gap-2 ${canSend?'':'opacity-60'}`}><input type="radio" name="document-processing" checked={external}
          disabled={busy||!canSend} onChange={()=>{key.current='';setExternal(true);}}/>
          <span>С помощью GigaChat: смысловая проверка заголовков и связей. Запросы могут быть платными; передаются только разрешённые технические ячейки.</span></label>
        {!canSend&&<p className="text-xs text-muted">
          {!files.length?'Выберите файлы, чтобы проверить допуск GigaChat.':
            checked===undefined&&!runs.error?'Проверяем допуск выбранных файлов.':
            'Для отправки в GigaChat нужен допуск каждой версии на этом объекте и настроенное подключение. Локальный анализ доступен.'}
        </p>}
      </div>
    </details>
    {error&&<p role="alert" className="text-sm text-rose-200">{error}</p>}
    <div className="flex flex-wrap gap-2">
      <Button disabled={busy||checking||!files.length||(external&&!canSend)} onClick={()=>void upload()}>{busy?'Загрузка…':external?(files.length>1?`Загрузить в GigaChat · ${files.length}`:'Загрузить и проверить в GigaChat'):files.length>1?`Загрузить документы · ${files.length}`:'Загрузить документ'}</Button>
      {selected&&<Button variant="ghost" disabled={busy} onClick={()=>{setUploadOpen(false);setFiles([]);setError('');}}>Отмена</Button>}
    </div>
  </section>;

  const [docSearch,setDocSearch]=useState('');
  const [docStatus,setDocStatus]=useState('all');
  const library=!selected&&<section className="space-y-3" aria-label="Документы объекта">
    <div className="flex flex-wrap items-end justify-between gap-2">
      <h3 className="font-semibold">Загруженные документы</h3>
      {!!runs.data?.total&&<span className="text-xs text-muted">Всего: {runs.data.total}</span>}
    </div>
    {runs.status==='loading'&&<p role="status">Загрузка документов…</p>}
    {runs.error&&<p role="alert" className="text-sm text-rose-200">{runs.error}</p>}
    {runs.data?.total===0&&<p className="text-sm text-muted">Документов пока нет. Загрузите первую книгу Excel.</p>}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="relative w-full max-w-xs">
            <input
              type="search"
              aria-label="Поиск по названию и версии на странице"
              value={docSearch}
              onChange={e=>setDocSearch(e.target.value)}
              placeholder="Поиск по названию и версии на странице…"
              className="h-9 w-full rounded-lg border border-[#1a2a31] bg-[#101c22] px-3 text-xs text-ink placeholder:text-muted focus:border-accent focus:outline-none"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              aria-label="Фильтр по статусу"
              value={docStatus}
              onChange={e=>setDocStatus(e.target.value as 'all'|'done'|'review'|'pending'|'failed')}
              className="h-9 rounded-lg border border-[#1a2a31] bg-[#101c22] px-3 text-xs font-medium text-ink focus:border-accent focus:outline-none"
            >
              <option value="all">Статус: Все</option>
              <option value="done">Обработан</option>
              <option value="review">Требует уточнения</option>
              <option value="pending">Обрабатывается</option>
              <option value="failed">Ошибка обработки</option>
            </select>
          </div>
        </div>
        {!!runs.data?.items.length&&(()=>{
          const q=docSearch.trim().toLowerCase();
          // Keep only the latest version per workbook so old replaced v1..vN don't clutter the library
          const latestByBook=new Map<string,{run:Run;versions:number}>();
          for(const r of runs.data.items){
            const key=r.book_id||r.filename||r.analysis_id;
            const prev=latestByBook.get(key);
            if(!prev){
              latestByBook.set(key,{run:r,versions:1});
            }else{
              prev.versions+=1;
              const isNewer=r.version>prev.run.version||
                (r.version===prev.run.version&&(r.created_at??'')>(prev.run.created_at??''));
              if(isNewer)prev.run=r;
            }
          }
          const latestItems=[...latestByBook.values()];
          const filtered=latestItems.filter(({run:r})=>{
            const cat=r.manifest.undone||r.state==='failed'?'failed':pending(r)?'pending':
              (r.training_state==='released'||r.state==='completed')?'done':'review';
            if(docStatus!=='all'&&cat!==docStatus)return false;
            if(!q)return true;
            return `${r.filename} v${r.version}`.toLowerCase().includes(q);
          });
          return <div className="overflow-x-auto rounded-xl border border-[#1a2a31] bg-[#101c22]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#1a2a31] bg-[#142329]/55 text-[11px] font-medium text-muted">
                <tr>
                  <th className="px-4 py-3">Название</th>
                  <th className="px-4 py-3">Содержимое</th>
                  <th className="px-4 py-3">Дата загрузки</th>
                  <th className="px-4 py-3">Версия</th>
                  <th className="px-4 py-3">Статус</th>
                  <th className="px-4 py-3 text-right">Действия</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a2a31]">
                {filtered.map(({run:r})=>{
                  const isFailed=r.manifest.undone||r.state==='failed';
                  const isPending=pending(r);
                  const isDone=!isFailed&&!isPending&&(r.training_state==='released'||r.state==='completed');
                  const statusLabel=isFailed?(r.manifest.undone?'Импорт отменён':'Ошибка обработки'):
                    isPending?`Обрабатывается · ${progressValue(r).percent}%`:isDone?'Обработан':'Требует уточнения';
                  const pillTone=isFailed?'bg-[#341619] text-[#f7b5b7]':
                    isPending?'bg-[#113834] text-[#9bf0e4]':
                    isDone?'bg-[#103228] text-[#9bf0cf]':'bg-[#2f2210] text-[#f7d392]';
                  const dotTone=isFailed?'bg-[#e56b6f]':
                    isPending?'bg-[#65d8ca]':
                    isDone?'bg-[#4fd1a5]':'bg-[#e5a94c]';
                  const ops=r.manifest.school_operations;
                  const eq=r.manifest.created_equipment;
                  const contentSummary=isFailed?'Не удалось обработать или импорт отменён':
                    ops&&eq?`Операции ТО (${ops}), оборудование (${eq})`:
                    ops?`Операции ТО (${ops})${r.training_revision?` · план v${r.training_revision}`:''}`:
                    r.training_revision?`График ТО · план v${r.training_revision}`:'Книга Excel';
                  const dtLabel=r.created_at
                    ? new Date(r.created_at).toLocaleString('ru-RU',{day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'})
                    : r.analysis_id.slice(0,8);
                  return <tr key={r.analysis_id} className="transition hover:bg-[#142329]/70">
                    <td className="px-4 py-3.5">
                      <Link to={`/documents?analysis=${r.analysis_id}`} className="inline-flex items-center gap-2.5 font-medium text-ink hover:text-accent">
                        <span className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-md text-[11px] font-bold ${isFailed?'bg-[#341619] text-[#f7b5b7]':'bg-[#113834] text-[#65d8ca]'}`} aria-hidden="true">
                          ⊞
                        </span>
                        <span className="truncate max-w-[260px]">{r.filename}</span>
                      </Link>
                    </td>
                    <td className="px-4 py-3.5 text-muted">{contentSummary}</td>
                    <td className="px-4 py-3.5 text-muted tabular-nums whitespace-nowrap">{dtLabel}</td>
                    <td className="px-4 py-3.5 font-mono text-muted">v{r.version}</td>
                    <td className="px-4 py-3.5 whitespace-nowrap">
                      <span className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-[11px] font-medium ${pillTone}`}>
                        <span className={`h-1.5 w-1.5 rounded-full ${dotTone}`} aria-hidden="true"/>
                        {statusLabel}
                      </span>
                    </td>
                    <td className="px-4 py-3.5 text-right whitespace-nowrap">
                      <div className="flex items-center justify-end gap-2">
                        {profile?.role==='chief_engineer'&&r.deletable===true&&
                          <Button type="button" size="sm" variant="danger" disabled={deleteBusy||deleteChecking} aria-label={`Удалить документ: ${r.filename}`} onClick={()=>void requestDelete(r)}>Удалить</Button>}
                        <Link to={`/documents?analysis=${r.analysis_id}`} className="font-medium text-accent hover:underline">
                          Открыть →
                        </Link>
                      </div>
                    </td>
                  </tr>;
                })}
                {!filtered.length&&<tr><td colSpan={6} className="px-4 py-6 text-center text-muted">Документы по фильтру не найдены.</td></tr>}
              </tbody>
            </table>
          </div>;
        })()}
    <Pager offset={offset} total={runs.data?.total??0} size={25} onChange={setOffset}/>
  </section>;

  return <div className="space-y-5">
    {deleteNotice&&<p role="status" className="rounded-xl border border-emerald-400/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">{deleteNotice}</p>}
    {!selected&&<div className="flex flex-wrap items-start justify-between gap-3">
      <div className="space-y-1">
        <h2 className="text-lg font-semibold">Документы объекта</h2>
        <p className="text-sm text-muted">Загрузите Excel один раз: система сохранит оригинал, покажет работы, неполные строки и подготовит график по известным данным.</p>
      </div>
      {!uploadOpen&&<Button variant="secondary" onClick={()=>setUploadOpen(true)}>+ Загрузить документы</Button>}
    </div>}
    {selected&&<div className="flex flex-wrap justify-end">
      {!uploadOpen&&<Button variant="secondary" onClick={()=>setUploadOpen(true)}>+ Загрузить документы</Button>}
    </div>}
    {uploadForm}
    {selected?<AnalysisResult key={`${selected}:${refresh}`} id={selected} timezone={timezone} onChanged={()=>setRefresh(n=>n+1)} onRequestDelete={requestDelete}/>:library}
    <Modal open={!!deleteTarget} title="Удалить документ навсегда?" tone="danger" onClose={closeDelete}
      description={deleteTarget?`Файл «${deleteTarget.filename}» (версия ${deleteTarget.version}) и все связанные с ним данные будут удалены.`:'Удаление документа и связанных данных.'}
      footer={<>
        <Button type="button" variant="secondary" disabled={deleteBusy} onClick={closeDelete}>Отмена</Button>
        <Button type="submit" form="permanent-delete-form" variant="danger" disabled={deleteBusy||!deletePassword||!deleteAck}>{deleteBusy?'Удаляем…':'Удалить навсегда'}</Button>
      </>}>
      <form id="permanent-delete-form" className="space-y-4 text-sm" onSubmit={e=>void confirmDelete(e)}>
        <Callout tone="danger">Будут удалены исходный Excel и все его версии, история анализов, уточнения, версии плана, созданные документом наряды и назначения, черновые регламенты и правила, а также созданные им шаблоны работ, системы и оборудование, если они не используются другими разделами. Действие необратимо.</Callout>
        <label className="block space-y-1"><span className="font-medium">Пароль главного инженера</span>
          <input aria-label="Пароль главного инженера" type="password" autoComplete="current-password" required disabled={deleteBusy}
            value={deletePassword} onChange={e=>setDeletePassword(e.target.value)}
            className="block w-full rounded-lg border border-line bg-canvas-soft px-3 py-2 text-ink"/></label>
        <label className="flex items-start gap-2"><input type="checkbox" checked={deleteAck} disabled={deleteBusy}
          onChange={e=>setDeleteAck(e.target.checked)}/><span>Подтверждаю полное удаление документа и связанных данных без возможности восстановления.</span></label>
        {deleteError&&<p role="alert" className="text-sm text-rose-300">{deleteError}</p>}
      </form>
    </Modal>
  </div>;
}

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { draftPlansApi, type DraftRecord, type MonthlyAssemblyOrigin } from '@/shared/api/draftPlans';
import { draftRevisionKey, portfolioPlansApi as api, type DraftRevisionRef, type MonthlyVersion } from '@/shared/api/portfolioPlans';
import { formatDate, formatDateTime, formatMonth, formatPersonHours } from '@/shared/lib/format';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { FieldCaption, Input, Textarea } from '@/shared/ui/Form';
import { ErrorState, LoadingState } from '@/shared/ui/States';

const selectionLimit = 12;
const refPattern = /^([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}):([1-9]\d{0,9})$/i;
const titles:Record<string,string> = {
  MISSING_OCCURRENCE:'Пропущено обязательство', DUPLICATE_OCCURRENCE:'Дублируется обязательство',
  UNEXPECTED_OCCURRENCE:'Обязательства нет в годовом плане', OCCURRENCE_CHANGED:'Условия обязательства изменились',
  OUTSIDE_SOURCE_PERIOD:'Исходная дата за пределами месяца', UNPLACED_OCCURRENCE:'Обязательство не размещено полностью',
  INVALID_SEGMENTS:'Несогласованные сегменты', WORKER_OVERLAP:'Пересечение по сотруднику',
  EQUIPMENT_OVERLAP:'Пересечение по оборудованию',
};

function parseSelection(values:string[]) {
  const refs:DraftRevisionRef[]=[];
  if(values.length>selectionLimit)return null;
  for(const value of values) {
    const match=refPattern.exec(value);
    if(!match||Number(match[2])>2_147_483_647||refs.some(ref=>ref.draft_id===match[1].toLowerCase()))return null;
    refs.push({draft_id:match[1].toLowerCase(),revision:Number(match[2])});
  }
  return refs;
}

function versionTitle(record:Pick<MonthlyVersion,'starts_on'|'title'|'revision'>) {
  return `${formatMonth(Number(record.starts_on.slice(0,4)),Number(record.starts_on.slice(5,7)))}: ${record.title}, версия ${record.revision}`;
}

function versionPath(record:Pick<MonthlyVersion,'draft_id'|'revision'|'import_id'>) {
  return '/planning?'+new URLSearchParams(record.import_id?
    {mode:'catalog',catalog:record.import_id,stage:'plan',draft:record.draft_id,revision:String(record.revision)}:
    {mode:'requirements',portfolio:record.draft_id,portfolio_revision:String(record.revision)});
}

export function AssemblyOrigin({origin,releaseAvailable=false}:{origin:MonthlyAssemblyOrigin;releaseAvailable?:boolean}) {
  const {annual,months}=origin;
  return <section className="space-y-2" aria-label="Годовой черновик из месячных версий">
    <Callout>{releaseAvailable?'Учебная синтетическая сборка: доступна отдельная подготовка предложения. Утверждение и выпуск требуют проверки и двух подтверждений.':'Выпуск собранного черновика недоступен. Календарь ППР не изменён.'}</Callout>
    <details className="rounded-lg border border-line p-3 text-sm">
      <summary className="font-semibold">Источники годовой сборки</summary>
      <p className="my-2">Годовой эталон: <Link className="text-accent underline break-words" to={versionPath(annual)}>{annual.title}, версия {annual.revision}</Link></p>
      <ul className="space-y-2">{months.map(month=><li key={draftRevisionKey(month)}>
        <Link className="text-accent underline break-words" to={versionPath(month)}>{versionTitle(month)}</Link>
      </li>)}</ul>
    </details>
  </section>;
}

function SaveAssembly({annual,months}:{annual:DraftRevisionRef;months:DraftRevisionRef[]}) {
  const [title,setTitle]=useState('Годовой черновик ППР'),[reason,setReason]=useState('');
  const [busy,setBusy]=useState(false),[error,setError]=useState(''),[saved,setSaved]=useState<DraftRecord>();
  const attempt=useRef<{payload:string;key:string}|null>(null);
  async function save() {
    if(busy||!title.trim()||!reason.trim())return;
    const payload=JSON.stringify([title.trim(),reason.trim()]);
    if(attempt.current?.payload!==payload)attempt.current={payload,key:crypto.randomUUID()};
    setBusy(true);setError('');
    try { setSaved(await api.assemble(annual,months,title.trim(),reason.trim(),attempt.current!.key)); }
    catch(cause){setError(cause instanceof Error?cause.message:'Не удалось сохранить годовой черновик.');}
    finally{setBusy(false);}
  }
  if(saved)return <div role="status" className="space-y-2">
    <p>Годовой черновик сохранён: {saved.title}, версия {saved.revision}.</p>
    <Link className="text-accent underline" to={versionPath(saved)}>Открыть сохранённый годовой черновик</Link>
  </div>;
  return <form className="space-y-2 border-t border-line pt-3" onSubmit={event=>{event.preventDefault();void save();}}>
    <p className="text-sm">Сохраняется новый черновик из этих версий. Исходные планы и календарь не изменятся.</p>
    <fieldset disabled={busy} className="min-w-0 space-y-3">
      <label className="block"><FieldCaption>Название годового черновика</FieldCaption>
        <Input required maxLength={256} value={title} onChange={event=>setTitle(event.target.value)}/></label>
      <label className="block"><FieldCaption>Основание сборки</FieldCaption>
        <Textarea required maxLength={2000} value={reason} onChange={event=>setReason(event.target.value)}/></label>
      <Button type="submit" disabled={!title.trim()||!reason.trim()}>{busy?'Сохранение…':'Сохранить годовой черновик'}</Button>
    </fieldset>
    {error&&<p role="alert" className="text-sm text-rose-200">{error}</p>}
  </form>;
}

function RevisionLink({reference,record}:{reference:DraftRevisionRef;record?:MonthlyVersion}) {
  const {key}=useLocation();
  if(record)return <Link className="text-accent underline break-words" to={versionPath(record)}>{versionTitle(record)}</Link>;
  // Returning to a history entry mounts a new lookup; Back cannot revive a pending one.
  return <RevisionLookup key={key} reference={reference}/>;
}

function RevisionLookup({reference}:{reference:DraftRevisionRef}) {
  const navigate=useNavigate();
  const active=useRef(false);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  useLayoutEffect(()=>{
    active.current=true;
    return ()=>{active.current=false;};
  },[]);
  return <>
    <Button variant="ghost" disabled={busy} onClick={async()=>{
      setBusy(true);setError('');
      try {
        const {record:found}=await draftPlansApi.overview(reference.draft_id,reference.revision);
        if(active.current)navigate(versionPath(found));
      }catch(cause){
        if(active.current)setError(cause instanceof Error?cause.message:'Не удалось открыть выбранную версию.');
      }finally{if(active.current)setBusy(false);}
    }}>Открыть черновик {reference.draft_id.slice(0,8)}, версия {reference.revision}</Button>
    {error&&<p role="alert">{error}</p>}
  </>;
}

function CheckReport({annual,selected,known,timezone,attempt,onRetry,mayAssemble}:{annual:DraftRevisionRef;selected:DraftRevisionRef[];
  known:Map<string,MonthlyVersion>;timezone:string;attempt:number;onRetry:()=>void;mayAssemble:boolean}) {
  const {key}=useLocation();
  const cacheKey=`monthly-check:${draftRevisionKey(annual)}:${selected.map(draftRevisionKey).join('|')}:${key}:${attempt}`;
  const query=useApiQuery(()=>api.monthlyCheck(annual,selected),[cacheKey],undefined,cacheKey);
  if(query.status==='loading')return <LoadingState label="Сверка выбранных версий"/>;
  if(query.status==='error')return <ErrorState title="Не удалось сверить версии" description={query.error}
    action={<Button variant="secondary" onClick={onRetry}>Повторить сверку</Button>}/>;
  const report=query.data,observations=report.source_observations;
  return <section className="min-w-0 space-y-3 rounded-lg border border-line p-3 sm:p-4" aria-label="Отчёт годовой сверки">
    <div role="status"><Callout tone={report.consistent?'success':'warning'}>
      <p className="font-semibold">{report.consistent?'Сохранённые версии согласуются':'В сохранённых версиях есть расхождения'}</p>
      <p>Учтено ровно по одному разу: {report.accounted_once} из {report.expected_occurrences}. Замечаний: {report.total_issues}.</p>
    </Callout></div>
    <p className="text-sm text-muted">Готовность к выпуску не проверялась. Календарь не изменён.</p>
    <section className="min-w-0 space-y-1 rounded-lg border border-line p-3 text-sm" aria-label="Исходные отметки Excel">
      <h4 className="font-semibold">Исходные отметки Excel</h4>
      {observations?<><p>Датированные отметки есть в {observations.months.length} из 12 месяцев {observations.year} года — по выбранным версиям.</p>
        {observations.months.length>0&&<p>{observations.months.map(month=>formatMonth(observations.year,Number(month.slice(5)))).join(', ')}</p>}
        <p className="text-muted">Полнота исходников не подтверждена. Отсутствие отметок не означает отсутствие работ.</p>
        {observations.undated_facts>0&&<p>Отметок без даты: {observations.undated_facts}.</p>}
        {observations.outside_year_facts>0&&<p>Отметок за пределами года: {observations.outside_year_facts}.</p>}
        {observations.invalid_versions>0&&<p>Сводка неполная. Не удалось проверить отметки в версиях: {observations.invalid_versions}.</p>}
      </>:<p className="text-muted">Нет сведений о датированных отметках выбранных версий.</p>}
    </section>
    {report.total_issues>0&&<>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-sm" aria-label="Итого по замечаниям">
        {Object.entries(report.issue_counts).map(([code,count])=><li key={code}>{titles[code]??code}: {count}</li>)}
      </ul>
      <ul className="divide-y divide-line text-sm" aria-label="Примеры замечаний">
        {report.issues.map((issue,index)=>{
          const revisions=issue.previous_segment&&issue.segment?[issue.previous_segment,issue.segment]:issue.drafts??[];
          const overlap=issue.overlap;
          return <li key={`${issue.code}:${index}`} className="min-w-0 space-y-1 py-3">
            <p className="font-semibold">{titles[issue.code]??issue.code}</p>
            {overlap&&<p>{formatDateTime(overlap.start_at,timezone)} — {formatDateTime(overlap.end_at,timezone)} · {
              formatPersonHours(String((Date.parse(overlap.end_at)-Date.parse(overlap.start_at))/60_000))
            } мин</p>}
            {revisions.length>0&&<ul className="space-y-1">
              {Array.from(new Map(revisions.map(ref=>[draftRevisionKey(ref),ref]))).map(([key,ref])=>
                <li key={key}><RevisionLink reference={ref} record={known.get(key)}/></li>)}
            </ul>}
            {(issue.resource_id||issue.occurrence_id)&&<details className="break-all text-xs text-muted">
              <summary className="cursor-pointer">Идентификаторы для сверки</summary>
              {issue.resource_id&&<p>Ресурс: {issue.resource_id}</p>}
              {issue.occurrence_id&&<p>Обязательство: {issue.occurrence_id}</p>}
              {issue.previous_segment&&<p>Первый сегмент: {issue.previous_segment.segment_id}</p>}
              {issue.segment&&<p>Второй сегмент: {issue.segment.segment_id}</p>}
            </details>}
          </li>;
        })}
      </ul>
      {report.total_issues>report.issues.length&&<p className="text-sm text-muted">Показано {report.issues.length} из {report.total_issues} замечаний.</p>}
    </>}
    {report.consistent&&mayAssemble&&<SaveAssembly annual={annual} months={selected}/>}
  </section>;
}

function MonthlyPicker({annual,year,timezone,selected,requested,invalid,onSelect,onRun,mayAssemble}:{annual:DraftRevisionRef;year:number;
  timezone:string;selected:DraftRevisionRef[];requested:boolean;invalid:boolean;mayAssemble:boolean;
  onSelect:(refs:DraftRevisionRef[])=>void;onRun:()=>void}) {
  const [offset,setOffset]=useState(0),[listAttempt,retryList]=useState(0),[attempt,retry]=useState(0);
  const [labels,setLabels]=useState<MonthlyVersion[]>([]);
  const [paginationFocused,setPaginationFocused]=useState(false);
  const query=useApiQuery(()=>api.monthlyVersions(year,offset),[year,offset,listAttempt],undefined,`monthly-versions:${year}:${offset}`);
  const previousTotal=useRef(0);
  useEffect(()=>{if(query.status==='success')previousTotal.current=query.data.total;},[query]);
  const total=query.data?.total??previousTotal.current;
  const canNext=offset+25<total && query.status==='success';
  const items=query.data?.items??[];
  const known=new Map([...labels,...items].map(row=>[draftRevisionKey(row),row]));
  const selectedIds=new Map(selected.map(ref=>[ref.draft_id,ref.revision]));
  const toggle=(record:MonthlyVersion)=>{
    const next=selected.filter(ref=>ref.draft_id!==record.draft_id);
    const remove=selectedIds.get(record.draft_id)===record.revision;
    if(!remove)next.push({draft_id:record.draft_id,revision:record.revision});
    setLabels(next.flatMap(ref=>{
      const version=known.get(draftRevisionKey(ref));
      return version?[version]:[];
    }));
    onSelect(next);
  };
  return <div className="space-y-3">
    <p className="text-sm text-muted">Выберите до 12 сохранённых месячных версий. Другая версия того же черновика заменит прежний выбор.</p>
    {invalid&&<Callout tone="warning">Набор в ссылке недействителен. Выберите версии заново.</Callout>}
    <p className="text-sm font-semibold">Выбрано: {selected.length} из {selectionLimit}</p>
    {selected.length>0&&<ul className="space-y-1 text-sm" aria-label="Выбранные версии">
      {selected.map(ref=>{
        const key=draftRevisionKey(ref),record=known.get(key);
        return <li key={key} className="flex flex-wrap items-center gap-x-2">
          <RevisionLink reference={ref} record={record}/>
          <Button variant="ghost" aria-label={`Убрать ${record?versionTitle(record):`черновик ${ref.draft_id.slice(0,8)}, версия ${ref.revision}`}`}
            onClick={()=>{setLabels(rows=>rows.filter(row=>row.draft_id!==ref.draft_id));onSelect(selected.filter(row=>row.draft_id!==ref.draft_id));}}>Убрать</Button>
        </li>;
      })}
    </ul>}
    {query.status==='loading'&&<LoadingState label="Загрузка сохранённых месячных версий"/>}
    {query.status==='error'&&<ErrorState description={query.error} action={<Button variant="secondary" onClick={()=>retryList(i=>i+1)}>Повторить загрузку списка</Button>}/>}
    {query.status==='success'&&<>
      {!query.data.total&&offset===0?<p className="text-sm">Нет сохранённых неопубликованных месячных версий на {year} год. Подготовьте месячный черновик и вернитесь к сверке.</p>:
        !items.length?<p className="text-sm">На этой странице больше нет версий. Вернитесь к предыдущей странице.</p>:
        <ul className="grid gap-2 sm:grid-cols-2" aria-label="Доступные месячные версии">
          {items.map(item=><li className="min-w-0" key={draftRevisionKey(item)}><Button variant="secondary"
            className="h-full w-full justify-start whitespace-normal break-words text-left" aria-label={versionTitle(item)}
            aria-pressed={selectedIds.get(item.draft_id)===item.revision}
            disabled={selected.length>=selectionLimit&&!selectedIds.has(item.draft_id)} onClick={()=>toggle(item)}>
            <span className="min-w-0"><span className="block">{versionTitle(item)}</span>
              <span className="block text-xs text-muted">{formatDate(item.starts_on)} — {formatDate(item.ends_on)}{
                selectedIds.get(item.draft_id)===item.revision?' · выбрана':''}</span></span>
          </Button></li>)}
        </ul>}
    </>}
    {(offset>0||total>25||paginationFocused)&&<nav aria-label="Страницы месячных версий" className="flex flex-wrap items-center gap-2 text-sm"
      onFocus={()=>setPaginationFocused(true)} onBlur={event=>{
        if(!event.currentTarget.contains(event.relatedTarget))setPaginationFocused(false);
      }}>
      <Button variant="secondary" aria-disabled={offset===0} onClick={()=>{if(offset>0)setOffset(offset-25);}}>Предыдущая</Button>
      <span>{offset<total?`${offset+1}–${Math.min(offset+25,total)} из ${total}`:`Страница ${offset/25+1}`}</span>
      <Button variant="secondary" aria-disabled={!canNext} onClick={()=>{if(canNext)setOffset(offset+25);}}>Следующая</Button>
    </nav>}
    <Button disabled={!selected.length||invalid} onClick={()=>{onRun();retry(i=>i+1);}}>Проверить выбранные версии</Button>
    {requested&&selected.length>0&&!invalid&&<CheckReport key={selected.map(draftRevisionKey).join('|')}
      annual={annual} selected={selected} known={known} timezone={timezone} attempt={attempt} onRetry={()=>retry(i=>i+1)}
      mayAssemble={mayAssemble}/>}
  </div>;
}

export default function AnnualMonthlyCheck({record,timezone,mayAssemble=false}:{record:DraftRecord;timezone:string;mayAssemble?:boolean}) {
  const [params,setParams]=useSearchParams();
  const id=useId();
  const scope=draftRevisionKey(record);
  const scoped=params.get('monthly_annual')===scope;
  const open=scoped&&params.get('monthly_open')==='1';
  const selected=scoped?parseSelection(params.getAll('monthly_revision')):[];
  const update=(action:(next:URLSearchParams)=>void)=>{
    setParams(previous=>{
      const next=new URLSearchParams(previous);
      if(next.get('monthly_annual')!==scope) {
        next.delete('monthly_revision');next.delete('monthly_report');
      }
      next.set('portfolio_revision',String(record.revision));
      next.set('monthly_annual',scope);
      action(next);
      return next;
    },{preventScrollReset:true});
  };
  return <section className="min-w-0 space-y-3 rounded-lg border border-line p-3 sm:p-4" aria-label="Годовая сверка">
    <Button variant="secondary" aria-expanded={open} aria-controls={id}
      onClick={()=>update(p=>{if(open)p.delete('monthly_open');else p.set('monthly_open','1');})}>Сверить месячные версии</Button>
    <div id={id} hidden={!open}>
      {open&&<><p className="mb-3 text-sm">Годовой эталон: <strong>{record.title}, версия {record.revision}</strong>. Проверка не записывает изменения в календарь.</p>
        <MonthlyPicker annual={record} year={Number(record.starts_on.slice(0,4))} timezone={timezone} selected={selected??[]}
          invalid={!selected} requested={params.get('monthly_report')==='1'} mayAssemble={mayAssemble}
          onRun={()=>{if(params.get('monthly_report')!=='1')update(p=>p.set('monthly_report','1'));}}
          onSelect={refs=>update(p=>{p.delete('monthly_revision');p.delete('monthly_report');
            refs.forEach(ref=>p.append('monthly_revision',draftRevisionKey(ref)));})}/></>}
    </div>
  </section>;
}

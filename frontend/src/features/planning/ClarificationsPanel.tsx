import {useMemo,useState} from 'react';
import {request} from '@/shared/api/request';
import {Button} from '@/shared/ui/Button';
import type {Calendar,Clarification,Work} from './SourceCalendar';

const statusLabel:Record<string,string>={
  open:'Нужно решение',
  confirmed:'Принято',
  deferred:'Пропущено',
  inherited:'По правилу объекта',
  partially_resolved:'Частично заполнено',
};
const errorMessage=(e:unknown)=>e instanceof Error?e.message:'Не удалось сохранить решение';
const cellCol=(cell?:string)=>cell?.match(/^[A-Za-z]+/)?.[0]?.toUpperCase();

function defaultSelected(item:Clarification){
  const rows=item.affected_rows??[];
  if(['duration','frequency','calendar','maintenance_kind'].includes(item.kind??''))return rows.length<=10?rows:[];
  return rows;
}

type Suggestion={
  label:string;
  reason:string;
  payload:Record<string,unknown>;
  durationMinutes?:number;
  frequency?:string;
  option?:string;
};

function medianOf(values:number[]):number|null{
  if(!values.length)return null;
  const sorted=[...values].sort((a,b)=>a-b);
  const mid=Math.floor(sorted.length/2);
  return sorted.length%2?sorted[mid]:(sorted[mid-1]+sorted[mid])/2;
}

function roundMinutes(raw:number):number{
  return Math.max(5,Math.round(raw/5)*5);
}

function formatMinutes(minutes:number):string{
  const total=Math.round(minutes);
  if(total<60)return `${total} мин`;
  const h=Math.floor(total/60);
  const m=total%60;
  return m?`${h} ч ${m} мин`:`${h} ч`;
}

function mostCommon(values:(string|undefined)[]):string|undefined{
  const counts=new Map<string,number>();
  for(const v of values){
    const key=v?.trim();
    if(!key)continue;
    counts.set(key,(counts.get(key)??0)+1);
  }
  let best:string|undefined;
  let bestCount=0;
  for(const [k,c] of counts){
    if(c>bestCount){best=k;bestCount=c;}
  }
  return best;
}

function buildSuggestion(
  item:Clarification,
  kind:string,
  rows:{row:number;op?:Work}[],
  allTasks:Work[],
):Suggestion|null{
  const rowIds=rows.map(r=>r.row);
  const needsRows=['duration','frequency','calendar','maintenance_kind'].includes(kind);

  if(kind==='duration'){
    if(!rowIds.length)return null;
    const estimateValues=rows
      .map(r=>Number(r.op?.duration_estimate?.minutes))
      .filter(n=>Number.isFinite(n)&&n>0);
    if(estimateValues.length){
      const est=roundMinutes(medianOf(estimateValues)??30);
      return {
        label:formatMinutes(est),
        reason:'по истории и регламентам объекта',
        durationMinutes:est,
        payload:{value:String(est),unit:'minutes',option:'Указать длительность',rows:rowIds},
      };
    }

    const validTasks=allTasks.filter(t=>typeof t.minutes==='number'&&t.minutes>0);
    const commonKind=mostCommon(rows.map(r=>r.op?.kind));
    const commonFreq=mostCommon(rows.map(r=>r.op?.frequency));

    const exact=commonKind&&commonFreq
      ? validTasks.filter(t=>t.kind===commonKind&&t.frequency===commonFreq).map(t=>t.minutes as number)
      : [];
    const byKind=commonKind
      ? validTasks.filter(t=>t.kind===commonKind).map(t=>t.minutes as number)
      : [];
    const allMins=validTasks.map(t=>t.minutes as number);

    let chosen:number|null=null;
    let reason='типовая длительность операции ТО';
    if(exact.length){
      chosen=medianOf(exact);
      reason=`по похожим ${commonKind} (${commonFreq}) в этом файле`;
    }else if(byKind.length){
      chosen=medianOf(byKind);
      reason=`по похожим ${commonKind} в этом файле`;
    }else if(allMins.length){
      chosen=medianOf(allMins);
      reason='медиана длительности работ в этом графике';
    }else{
      chosen=30;
    }
    const minutes=roundMinutes(chosen??30);
    return {
      label:formatMinutes(minutes),
      reason,
      durationMinutes:minutes,
      payload:{value:String(minutes),unit:'minutes',option:'Указать длительность',rows:rowIds},
    };
  }

  if(kind==='frequency'){
    if(!rowIds.length)return null;
    const commonKind=mostCommon(rows.map(r=>r.op?.kind));
    const byKindFreq=commonKind
      ? mostCommon(allTasks.filter(t=>t.kind===commonKind).map(t=>t.frequency))
      : undefined;
    const fallback=commonKind?.includes('ТО3')?'1/год':commonKind?.includes('ТО2')?'1/кв':'1/мес';
    const freq=byKindFreq||fallback;
    return {
      label:freq,
      reason:byKindFreq?`по похожим ${commonKind} в этом файле`:'стандартная периодичность по виду ТО',
      frequency:freq,
      payload:{frequency:freq,rows:rowIds},
    };
  }

  // Nonstandard maintenance codes must NOT be auto-classified by batch button — require explicit human pick.
  if(kind==='maintenance_kind'){
    return null;
  }

  const options=item.options??[];
  if(options.length>0){
    const preferred=
      options.find(o=>/последовательный проход|одно окно|на весь маршрут|сохранить/i.test(o))
      ?? options.find(o=>!/позже|отлож|пропустить/i.test(o))
      ?? options[0];
    if(preferred){
      return {
        label:preferred,
        reason:'стандартный вариант для этого формата графика',
        option:preferred,
        payload:{option:preferred,...(needsRows?{rows:rowIds}:{})},
      };
    }
  }

  if(kind==='calendar'&&rowIds.length){
    return {
      label:'окно 1–28 число',
      reason:'равномерное распределение в пределах месяца',
      payload:{window:[1,28],rows:rowIds},
    };
  }

  return null;
}

function primaryButtonLabel(kind:string, option:string):string{
  if(kind==='duration')return 'Ввести длительность';
  if(kind==='maintenance_kind')return 'Подтвердить код';
  if(kind==='calendar')return /одно окно/i.test(option)?'Объединить в окно':'Подтвердить';
  if(kind==='frequency')return 'Сохранить периодичность';
  if(kind==='unmarked')return 'Подтвердить';
  return 'Подтвердить';
}

function formatDiffSummary(kind:string, rows:number[], value:string, unit:'minutes'|'hours', frequency:string, option:string, windowFrom:string, windowTo:string):string|null{
  const rowText=rows.length?`стр. ${rows.slice(0,5).join(', ')}${rows.length>5?'…':''}`:'выбранные строки';
  if(kind==='duration'&&value.trim()){
    const unitText=unit==='hours'?'ч':'мин';
    return `Изменение (${rowText}): было «не указано» → станет «${value.trim()} ${unitText}»`;
  }
  if(kind==='maintenance_kind'&&option){
    return `Изменение (${rowText}): было «нестандартный код» → станет «${option}»`;
  }
  if(kind==='frequency'&&frequency.trim()){
    return `Изменение (${rowText}): было «не указано» → станет «${frequency.trim()}»`;
  }
  if(kind==='calendar'){
    if(windowFrom&&windowTo)return `Изменение (${rowText}): будет задано окно ${windowFrom}–${windowTo} число`;
    if(option)return `Изменение (${rowText}): трактовка «${option}»`;
  }
  if((kind==='group_scope'||kind==='overload_scope'||kind==='norm_scope')&&option){
    return `Изменение (${rowText}): трактовка нормы «${option}»`;
  }
  return null;
}

export function ClarificationsPanel({calendar,path,onResolved,onOpenPlan,onOpenRow,compact=false,extraNotes=[]}:{
  calendar:Calendar;path:string;onResolved:()=>void;onOpenPlan?:()=>void;
  onOpenRow?:(row:number,sheet?:string,column?:string)=>void;compact?:boolean;extraNotes?:string[];
}){
  const items=calendar.clarifications??[];
  const [busy,setBusy]=useState('');
  const [batchProgress,setBatchProgress]=useState('');
  const [error,setError]=useState('');
  const [message,setMessage]=useState('');
  const ops=useMemo(()=>{
    const map=new Map<string,Work>();
    for(const op of [...calendar.tasks,...calendar.excluded]){
      map.set(`${op.sheet??calendar.source}:${op.row}`,op);
      map.set(String(op.row),op);
    }
    return map;
  },[calendar]);

  const enriched=useMemo(()=>items.map(item=>{
    const kind=item.kind??item.id;
    const status=item.status??'open';
    const rows=(item.affected_rows??[]).map(row=>({row,op:ops.get(`${item.sheet??calendar.source}:${row}`)??ops.get(String(row))}));
    const suggestion=buildSuggestion(item,kind,rows,calendar.tasks);
    return {item,kind,status,rows,suggestion};
  }),[items,ops,calendar.source,calendar.tasks]);

  const openEntries=enriched.filter(e=>e.status==='open'||e.status==='partially_resolved');
  const unmarkedOpen=openEntries.filter(e=>e.kind==='unmarked');
  const activeOpen=openEntries.filter(e=>e.kind!=='unmarked');
  const blockingEntries=activeOpen.filter(e=>['duration','frequency','maintenance_kind'].includes(e.kind)||e.item.blocking);
  const interpretationEntries=activeOpen.filter(e=>!blockingEntries.includes(e));
  const resolvedEntries=enriched.filter(e=>e.status!=='open'&&e.status!=='partially_resolved');
  const actionable=activeOpen.filter(e=>!!e.suggestion);

  // Peak daily load explanation: "из 880 мин планового ТО занято 22% (194 мин)"
  const workerCount=Math.max(1,calendar.worker_count||calendar.workers?.length||1);
  const dailyFundMin=(calendar.capacity||880)*workerCount;
  const peakMin=calendar.days?.length?Math.max(0,...calendar.days.map(d=>Number(d.minutes)||0)):0;
  const peakPct=dailyFundMin>0?Math.round((peakMin/dailyFundMin)*100):0;

  async function send(item:Clarification, action:'confirm'|'defer'|'reset', body:Record<string,unknown>={}){
    if(busy||batchProgress)return;
    setBusy(item.id);setError('');setMessage('');
    try{
      await request(`${path}/clarifications/${encodeURIComponent(item.id)}`,{
        method:'POST',body:JSON.stringify({request_id:crypto.randomUUID(),action,remember:true,
          expected_revision:item.revision??0,...body}),
      });
      setMessage(action==='defer'?'Строки пропущены (оставлены вне графика).':action==='reset'?'Решение отменено.':'Решение применено; расчёт обновлён.');
      onResolved();
    }catch(e){setError(errorMessage(e));}finally{setBusy('');}
  }

  async function applyAllRecommendations(openPlanAfter:boolean){
    if(busy||batchProgress||!actionable.length)return;
    setError('');setMessage('');
    let applied=0;
    try{
      for(let i=0;i<actionable.length;i++){
        const {item,suggestion}=actionable[i];
        if(!suggestion)continue;
        setBatchProgress(`Применяем ${i+1} из ${actionable.length}…`);
        await request(`${path}/clarifications/${encodeURIComponent(item.id)}`,{
          method:'POST',
          body:JSON.stringify({
            request_id:crypto.randomUUID(),
            action:'confirm',
            remember:true,
            expected_revision:item.revision??0,
            ...suggestion.payload,
          }),
        });
        applied++;
      }
      setMessage(`Применены подсказки (${applied}); расчёт обновлён.`);
      onResolved();
      if(openPlanAfter&&onOpenPlan)onOpenPlan();
    }catch(e){
      setError(errorMessage(e));
      if(applied>0)onResolved();
    }finally{
      setBatchProgress('');
    }
  }

  return <section className="min-w-0 space-y-5" aria-label="Проверка документа">
    {/* 1. Executive KPI Strip (4 balanced tiles) */}
    {!compact&&<div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4">
        <p className="text-xs font-medium text-muted">Работы в графике</p>
        <p className="mt-1.5 text-2xl font-semibold tracking-tight text-ink tabular-nums">{calendar.tasks.length}</p>
        <p className="mt-1 text-xs text-muted">{calendar.count} выполнений за месяц</p>
      </div>

      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4">
        <p className="text-xs font-medium text-muted">Вне расчёта</p>
        <p className={`mt-1.5 text-2xl font-semibold tracking-tight tabular-nums ${calendar.excluded.length?'text-amber-200':'text-ink'}`}>
          {calendar.excluded.length}
        </p>
        <p className="mt-1 text-xs text-muted">
          {calendar.excluded.length?'без отметок или длительности':'все строки учтены'}
        </p>
      </div>

      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs font-medium text-muted">Пик за день</p>
          <span className="text-[11px] text-muted">{workerCount} сотр.</span>
        </div>
        <p className={`mt-1.5 text-2xl font-semibold tracking-tight tabular-nums ${peakPct>100?'text-rose-300':peakPct>85?'text-amber-200':'text-accent'}`}>
          {peakPct}%
        </p>
        <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
          <div
            className={`h-full rounded-full transition-all ${peakPct>100?'bg-rose-400':peakPct>85?'bg-amber-400':'bg-accent'}`}
            style={{width:`${Math.min(100,Math.max(4,peakPct))}%`}}
          />
        </div>
        <p className="mt-1.5 text-xs text-muted tabular-nums">
          {Math.round(peakMin).toLocaleString('ru-RU')} из {dailyFundMin.toLocaleString('ru-RU')} мин ТО
        </p>
      </div>

      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-4 flex flex-col justify-between">
        <div>
          <p className="text-xs font-medium text-muted">Статус проверки</p>
          <p className={`mt-1.5 text-lg font-semibold tracking-tight ${activeOpen.length===0?'text-emerald-300':'text-amber-200'}`}>
            {activeOpen.length===0?'Проверка завершена':`Нужно решений: ${activeOpen.length}`}
          </p>
        </div>
        <p className="mt-2 text-xs text-muted">Оригинал .xlsx сохранён</p>
      </div>
    </div>}

    {/* 2. Single clean Action Banner */}
    {!compact&&activeOpen.length===0&&onOpenPlan&&<div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-emerald-400/25 bg-gradient-to-r from-emerald-500/[0.08] via-[#101c22] to-[#101c22] px-5 py-4">
      <div className="min-w-0 space-y-0.5">
        <p className="text-sm font-semibold text-ink">Все спорные строки разобраны</p>
        <p className="text-xs text-muted">График смен пересчитан с учётом ваших решений — можно проверять нагрузку и выдавать наряды.</p>
      </div>
      <Button size="sm" onClick={onOpenPlan}>Перейти к графику и сменам →</Button>
    </div>}

    {!compact&&actionable.length>0&&<div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-accent/30 bg-gradient-to-r from-accent/[0.08] via-[#101c22] to-[#101c22] px-5 py-4">
      <div className="min-w-0 space-y-0.5">
        <p className="text-sm font-semibold text-ink">Подобраны подсказки для {actionable.length} из {activeOpen.length} вопросов</p>
        <p className="text-xs text-muted">Проверьте карточки ниже или примените подсказки разом и перейдите к графику.</p>
      </div>
      <Button size="sm" disabled={!!busy||!!batchProgress} onClick={()=>void applyAllRecommendations(!!onOpenPlan)}>
        {batchProgress||(onOpenPlan?`Принять подсказки (${actionable.length}) и открыть график`:`Принять подсказки (${actionable.length})`)}
      </Button>
    </div>}

    {message&&<p role="status" className="text-sm text-emerald-300">{message}</p>}
    {error&&<p role="alert" className="text-sm text-rose-300">{error}</p>}

    {/* 3. Blocking items */}
    {blockingEntries.length>0&&<div className="space-y-2.5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">Блокирует расчёт смен · {blockingEntries.length}</h3>
        <span className="text-xs text-muted">Без вашего решения эти работы не попадут в план</span>
      </div>
      <div className="space-y-3">
        {blockingEntries.map(({item,kind,status,rows,suggestion})=>(
          <ClarificationCard key={item.id} item={item} kind={kind} status={status} locked={false} rows={rows}
            suggestion={suggestion} priority="blocking" defaultSheet={calendar.source} onOpenRow={onOpenRow}
            busy={busy===item.id||!!batchProgress} onSend={(action,body)=>void send(item,action,body)}
            onReset={()=>void send(item,'reset')}/>
        ))}
      </div>
    </div>}

    {/* 4. Interpretation items */}
    {interpretationEntries.length>0&&<div className="space-y-2.5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold text-ink">Подтвердить трактовку · {interpretationEntries.length}</h3>
        <span className="text-xs text-muted">Влияет на подсчёт часов в смене</span>
      </div>
      <div className="space-y-3">
        {interpretationEntries.map(({item,kind,status,rows,suggestion})=>(
          <ClarificationCard key={item.id} item={item} kind={kind} status={status} locked={false} rows={rows}
            suggestion={suggestion} priority="interpretation" defaultSheet={calendar.source} onOpenRow={onOpenRow}
            busy={busy===item.id||!!batchProgress} onSend={(action,body)=>void send(item,action,body)}
            onReset={()=>void send(item,'reset')}/>
        ))}
      </div>
    </div>}

    {/* 5. Informational & history (collapsed by default) */}
    {(unmarkedOpen.length>0||resolvedEntries.length>0||extraNotes.length>0)&&<div className="space-y-2.5">
      {unmarkedOpen.map(({item,rows})=>(
        <details key={item.id} className="rounded-xl border border-[#1a2a31] bg-[#101c22]/80 px-5 py-3.5 text-sm">
          <summary className="flex cursor-pointer items-center justify-between gap-2 font-medium text-ink-soft hover:text-ink">
            <span>Не запланированы на этот месяц (нет отметок в календаре)</span>
            <span className="rounded-md bg-white/[0.06] px-2 py-0.5 text-xs tabular-nums text-muted">{rows.length||item.affected_rows.length}</span>
          </summary>
          <div className="mt-3 space-y-2 border-t border-[#1a2a31] pt-3 text-xs text-ink-soft">
            <p>В исходной таблице на выбранный месяц для этих строк нет отметок — они не включены в нагрузку.</p>
            {rows.length>0&&<ul className="max-h-40 space-y-1 overflow-auto rounded-lg border border-line/60 bg-canvas-soft/40 p-2.5">
              {rows.map(({row,op})=>{
                const col=cellCol(item.source_column)||cellCol(op?.title_cell)||'B';
                return <li key={row} className="flex flex-wrap items-center justify-between gap-2">
                  <span><strong className="text-ink">стр. {row}</strong> · {op?.title||'строка'}{op?.frequency?` · ${op.frequency}`:''}{op?.minutes?` · ${op.minutes} мин`:''}</span>
                  {onOpenRow&&<button type="button" className="font-mono text-[11px] font-medium text-accent hover:underline"
                    onClick={()=>onOpenRow(row,item.sheet??op?.sheet??calendar.source,col)}>{col}{row} →</button>}
                </li>;
              })}
            </ul>}
          </div>
        </details>
      ))}

      {resolvedEntries.length>0&&<details className="rounded-xl border border-[#1a2a31] bg-[#101c22]/80 px-5 py-3.5 text-sm">
        <summary className="flex cursor-pointer items-center justify-between gap-2 font-medium text-ink-soft hover:text-ink">
          <span>Принятые решения и журнал изменений</span>
          <span className="rounded-md bg-[#113834] px-2 py-0.5 text-xs font-medium tabular-nums text-[#9bf0e4]">{resolvedEntries.length}</span>
        </summary>
        <div className="mt-3 space-y-2.5 border-t border-[#1a2a31] pt-3">
          {resolvedEntries.map(({item,kind,status,rows,suggestion})=>(
            <ClarificationCard key={item.id} item={item} kind={kind} status={status} locked={status==='confirmed'} rows={rows}
              suggestion={suggestion} priority="resolved" defaultSheet={calendar.source} onOpenRow={onOpenRow}
              busy={busy===item.id||!!batchProgress} onSend={(action,body)=>void send(item,action,body)}
              onReset={()=>void send(item,'reset')}/>
          ))}
        </div>
      </details>}

      {extraNotes.length>0&&<details className="rounded-xl border border-[#1a2a31] bg-[#101c22]/80 px-5 py-3.5 text-sm">
        <summary className="flex cursor-pointer items-center justify-between gap-2 font-medium text-ink-soft hover:text-ink">
          <span>Дополнительные заметки разбора</span>
          <span className="rounded-md bg-white/[0.06] px-2 py-0.5 text-xs tabular-nums text-muted">{extraNotes.length}</span>
        </summary>
        <ul className="mt-3 list-inside list-disc space-y-1 border-t border-[#1a2a31] pt-3 text-xs text-ink-soft">
          {extraNotes.map(note=><li key={note}>{note}</li>)}
        </ul>
      </details>}
    </div>}
  </section>;
}

function ClarificationCard({item,kind,status,locked,rows,suggestion,priority,busy,onSend,onReset,onlyRows,defaultSheet,onOpenRow}:{
  item:Clarification;kind:string;status:string;locked:boolean;
  rows:{row:number;op?:Work}[];
  suggestion?:Suggestion|null;
  priority:'blocking'|'interpretation'|'resolved';
  busy:boolean;
  onSend:(action:'confirm'|'defer',body:Record<string,unknown>)=>void;
  onReset:()=>void;
  onlyRows?:number[];
  defaultSheet?:string;
  onOpenRow?:(row:number,sheet?:string,column?:string)=>void;
}){
  const [selected,select]=useState<number[]>(()=>onlyRows??defaultSelected(item));
  const [value,setValue]=useState(()=>
    kind==='duration'&&suggestion?.durationMinutes?String(suggestion.durationMinutes):''
  );
  const [unit,setUnit]=useState<'minutes'|'hours'>('minutes');
  const [frequency,setFrequency]=useState(()=>
    kind==='frequency'&&suggestion?.frequency?suggestion.frequency:''
  );
  const [option,setOption]=useState(()=>item.option||(suggestion?.option??''));
  const [windowFrom,setWindowFrom]=useState('');
  const [windowTo,setWindowTo]=useState('');
  const needsRows=['duration','frequency','calendar','maintenance_kind'].includes(kind);
  const groups=useMemo(()=>{
    if(!needsRows)return [];
    const map=new Map<string,number[]>();
    for(const {row,op} of rows){
      const label=[op?.frequency||'Без периодичности',op?.kind||'Без вида ТО'].join(' · ');
      map.set(label,[...(map.get(label)||[]),row]);
    }
    return [...map.entries()];
  },[rows,needsRows]);

  function confirm(){
    const body:Record<string,unknown>={};
    if(option)body.option=option;
    if(needsRows)body.rows=selected;
    if(kind==='duration'){
      if(!value.trim())return;
      body.value=value.trim();body.unit=unit;body.option=option||'Указать длительность';
    }else if(kind==='frequency'){
      if(!frequency.trim())return;
      body.frequency=frequency.trim();
    }else if(kind==='maintenance_kind'){
      if(!option)return;
    }else if(kind==='calendar'){
      if(windowFrom&&windowTo)body.window=[Number(windowFrom),Number(windowTo)];
      if(!body.window&&!option)return;
    }
    onSend('confirm',body);
  }

  const canSubmit=
    !busy &&
    (!needsRows || selected.length>0) &&
    (kind!=='duration' || !!value.trim()) &&
    (kind!=='frequency' || !!frequency.trim()) &&
    (kind!=='maintenance_kind' || !!option) &&
    (kind!=='calendar' || !!option || (!!windowFrom&&!!windowTo));

  const diffPreview=!locked?formatDiffSummary(kind,selected.length?selected:item.affected_rows,value,unit,frequency,option,windowFrom,windowTo):null;

  const borderTone=
    status==='deferred'?'border-amber-400/30 bg-amber-400/[0.04]':
    priority==='blocking'?'border-amber-400/35 bg-[#101c22]':
    'border-[#1a2a31] bg-[#101c22]';

  const visibleOptions=(item.options??[]).filter(o=>!/^отложить$|^уточнить позже$/i.test(o.trim()));

  return <article className={`space-y-3 rounded-xl border p-4 text-sm ${borderTone}`}>
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0">
        <strong className="break-words text-ink">{item.title}</strong>
        {item.sheet&&<span className="ml-2 text-xs text-muted">лист «{item.sheet}»</span>}
        {onOpenRow&&rows.length===1&&(()=>{
          const r0=rows[0];
          const col=cellCol(item.source_column)||cellCol(r0.op?.source)||cellCol(r0.op?.title_cell)||'B';
          return <button type="button" className="ml-2 font-mono text-xs font-medium text-accent hover:underline"
            onClick={()=>onOpenRow(r0.row,item.sheet??r0.op?.sheet??defaultSheet,col)}>
            Ячейка {col}{r0.row} →
          </button>;
        })()}
      </div>
      <span className={`rounded px-2 py-0.5 text-xs font-medium ${
        status==='confirmed'||status==='inherited'?'bg-emerald-400/15 text-emerald-200':
        status==='deferred'?'bg-amber-400/15 text-amber-200':
        priority==='blocking'?'bg-amber-400/15 text-amber-200':'bg-sky-400/15 text-sky-200'
      }`}>
        {statusLabel[status]??status}
      </span>
    </div>

    <p className="text-xs leading-relaxed text-ink-soft">{item.detail}</p>

    {!locked&&suggestion&&<div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-accent/25 bg-accent/[0.05] px-3 py-2 text-xs">
      <span className="text-ink-soft">
        Подсказка: <strong className="text-accent">{suggestion.label}</strong> · {suggestion.reason}
      </span>
      {kind==='duration'&&suggestion.durationMinutes&&value!==String(suggestion.durationMinutes)&&<button type="button"
        className="font-medium text-accent underline" onClick={()=>{setValue(String(suggestion.durationMinutes));setUnit('minutes');}}>
        Подставить
      </button>}
      {kind==='frequency'&&suggestion.frequency&&frequency!==suggestion.frequency&&<button type="button"
        className="font-medium text-accent underline" onClick={()=>setFrequency(suggestion.frequency!)}>
        Подставить
      </button>}
    </div>}

    {locked?<div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted">
      <span>{item.option?`Выбрано: ${item.option}`:'Решение применено к расчёту'}</span>
      <button type="button" className="font-medium text-accent underline" disabled={busy} onClick={onReset}>Изменить решение</button>
    </div>:<>
      {needsRows&&rows.length>0&&(onlyRows ? <p className="text-xs text-muted">
        Строка {onlyRows[0]} · {rows.find(r=>r.row===onlyRows[0])?.op?.title||'работа'}
      </p> : <div className="space-y-1.5">
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className="rounded border border-line px-2 py-1 text-xs text-ink-soft hover:text-ink" onClick={()=>select(rows.map(r=>r.row))}>
            Выбрать все · {rows.length}
          </button>
          {rows.length>5&&<button type="button" className="rounded border border-line px-2 py-1 text-xs text-ink-soft hover:text-ink" onClick={()=>select([])}>Снять выбор</button>}
          {groups.length>1&&groups.map(([label,list])=><button key={label} type="button"
            className="rounded border border-line px-2 py-1 text-xs text-ink-soft hover:text-ink" onClick={()=>select(list)}>
            {label} · {list.length}
          </button>)}
        </div>
        <div className="max-h-40 space-y-1 overflow-auto rounded-lg border border-line/60 bg-canvas-soft/50 p-2 text-xs">
          {rows.map(({row,op})=>{
            const col=cellCol(item.source_column)||cellCol(op?.source)||cellCol(op?.title_cell)||'B';
            return <div key={row} className="flex items-start justify-between gap-2">
              <label className="flex min-w-0 items-start gap-2 cursor-pointer">
                <input type="checkbox" className="mt-0.5" checked={selected.includes(row)} disabled={busy}
                  onChange={e=>select(e.target.checked?[...selected,row]:selected.filter(r=>r!==row))}/>
                <span className="text-ink-soft">
                  <strong className="text-ink">стр. {row}</strong> · {op?.title||'строка'}
                  {op?.kind?` · ${op.kind}`:''}{op?.frequency?` · ${op.frequency}`:''}
                  {op?.minutes?` · ${op.minutes} мин`:''}
                </span>
              </label>
              {onOpenRow&&<button type="button" className="shrink-0 font-mono text-[11px] font-medium text-accent hover:underline"
                onClick={()=>onOpenRow(row,item.sheet??op?.sheet??defaultSheet,col)}>
                {col}{row} →
              </button>}
            </div>;
          })}
        </div>
      </div>)}

      {kind==='duration'&&<div className="flex flex-wrap items-end gap-2">
        <label className="text-xs text-muted">Длительность
          <input className="mt-1 block w-28 rounded-lg border border-line bg-canvas-soft p-2 text-sm text-ink" inputMode="decimal"
            placeholder="например, 30" value={value} onChange={e=>setValue(e.target.value)} disabled={busy}/>
        </label>
        <label className="text-xs text-muted">Единица
          <select className="mt-1 block rounded-lg border border-line bg-canvas-soft p-2 text-sm text-ink" value={unit}
            onChange={e=>setUnit(e.target.value as 'minutes'|'hours')} disabled={busy}>
            <option value="minutes">минуты</option><option value="hours">часы</option>
          </select>
        </label>
      </div>}

      {kind==='frequency'&&<label className="block text-xs text-muted">Периодичность
        <input className="mt-1 block w-48 rounded-lg border border-line bg-canvas-soft p-2 text-sm text-ink"
          placeholder="например, 1/мес" value={frequency} onChange={e=>setFrequency(e.target.value)} disabled={busy}/>
        <span className="mt-1.5 flex flex-wrap gap-1">
          {['1/сутки','1/нед','1/мес','1/кв','1/год','2/год'].map(v=><button key={v} type="button"
            className="rounded border border-line px-2 py-0.5 text-xs text-ink-soft hover:border-accent hover:text-ink" onClick={()=>setFrequency(v)}>{v}</button>)}
        </span>
      </label>}

      {kind==='calendar'&&<div className="flex flex-wrap items-end gap-2">
        <label className="text-xs text-muted">Окно с
          <input className="mt-1 block w-20 rounded-lg border border-line bg-canvas-soft p-2 text-sm text-ink" type="number" min={1} max={31}
            value={windowFrom} onChange={e=>setWindowFrom(e.target.value)} disabled={busy}/>
        </label>
        <label className="text-xs text-muted">по
          <input className="mt-1 block w-20 rounded-lg border border-line bg-canvas-soft p-2 text-sm text-ink" type="number" min={1} max={31}
            value={windowTo} onChange={e=>setWindowTo(e.target.value)} disabled={busy}/>
        </label>
      </div>}

      {visibleOptions.length>0&&kind!=='duration'&&<fieldset className="space-y-1.5" disabled={busy}>
        <legend className="text-xs text-muted">Выберите вариант</legend>
        {visibleOptions.map(candidate=><label key={candidate} className="flex items-center gap-2 text-xs text-ink cursor-pointer">
          <input type="radio" name={`clarification-${item.id}`} checked={option===candidate} onChange={()=>setOption(candidate)}/>
          <span>{candidate}</span>
          {suggestion?.option===candidate&&<span className="rounded bg-accent/15 px-1.5 py-0.5 text-[11px] font-medium text-accent">рекомендуется</span>}
        </label>)}
      </fieldset>}

      {diffPreview&&<p className="rounded-lg border border-line/60 bg-canvas-soft/60 px-3 py-1.5 text-xs text-ink-soft">
        {diffPreview}
      </p>}

      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={!canSubmit} onClick={confirm}>
          {primaryButtonLabel(kind, option)}
        </Button>
        <Button size="sm" variant="secondary" disabled={busy} onClick={()=>onSend('defer',{option:'Пропустить'})}>
          Пропустить
        </Button>
        {status==='deferred'&&<Button size="sm" variant="ghost" disabled={busy} onClick={onReset}>Вернуть в проверку</Button>}
      </div>
    </>}
  </article>;
}

export function RowClarification({calendar,path,row,sheet,onResolved}:{
  calendar:Calendar;path:string;row:number;sheet?:string;onResolved:()=>void;
}){
  const [busyId,setBusyId]=useState('');
  const [error,setError]=useState('');
  const [message,setMessage]=useState('');
  const sourceSheet=sheet??calendar.source;
  const inlineKinds=new Set(['duration','frequency','calendar','maintenance_kind']);
  const items=(calendar.clarifications??[]).filter(item=>
    inlineKinds.has(item.kind??item.id)&&
    (item.sheet??calendar.source)===sourceSheet&&
    (item.affected_rows??[]).includes(row)&&
    !['confirmed','inherited'].includes(item.status??'open'));
  if(!items.length)return null;
  const op=[...calendar.tasks,...calendar.excluded].find(candidate=>
    candidate.row===row&&(candidate.sheet??calendar.source)===sourceSheet);
  async function send(item:Clarification,action:'confirm'|'defer'|'reset',body:Record<string,unknown>={}){
    if(busyId)return;
    setBusyId(item.id);setError('');setMessage('');
    try{
      await request(`${path}/clarifications/${encodeURIComponent(item.id)}`,{
        method:'POST',body:JSON.stringify({request_id:crypto.randomUUID(),action,remember:true,
          expected_revision:item.revision??0,...body}),
      });
      setMessage(action==='defer'?'Пропущено.':action==='reset'?'Решение отменено.':'Сохранено; расчёт обновлён.');
      onResolved();
    }catch(e){setError(errorMessage(e));}finally{setBusyId('');}
  }
  return <details className="mt-2 rounded-xl border border-accent/30 bg-accent/[0.04] p-3 text-xs">
    <summary className="cursor-pointer font-medium text-accent">Уточнить данные для этой строки</summary>
    <div className="mt-2 space-y-2">
      {message&&<p role="status" className="text-emerald-300">{message}</p>}
      {error&&<p role="alert" className="text-rose-300">{error}</p>}
      {items.map(item=>{
        const kind=item.kind??item.id;
        const suggestion=buildSuggestion(item,kind,[{row,op}],calendar.tasks);
        return <ClarificationCard key={item.id} item={item} kind={kind}
          status={item.status??'open'} locked={item.status==='confirmed'}
          rows={[{row,op}]} suggestion={suggestion} priority="blocking" busy={busyId===item.id} onlyRows={[row]}
          onSend={(action,body)=>void send(item,action,body)} onReset={()=>void send(item,'reset')}/>;
      })}
    </div>
  </details>;
}

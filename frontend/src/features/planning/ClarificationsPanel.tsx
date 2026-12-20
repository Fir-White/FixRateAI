import {useMemo,useState} from 'react';
import {request} from '@/shared/api/request';
import {Button} from '@/shared/ui/Button';
import type {Calendar,Clarification,Work} from './SourceCalendar';

const statusLabel:Record<string,string>={
  open:'Требует ответа',confirmed:'Подтверждено',deferred:'Отложено',
  inherited:'Применено сохранённое правило',partially_resolved:'Частично разрешено',
};
const errorMessage=(e:unknown)=>e instanceof Error?e.message:'Не удалось сохранить решение';

function defaultSelected(item:Clarification){
  const rows=item.affected_rows??[];
  if(['duration','frequency','calendar'].includes(item.kind??''))return rows.length<=5?rows:[];
  return rows;
}

export function ClarificationsPanel({calendar,path,onResolved,compact=false}:{
  calendar:Calendar;path:string;onResolved:()=>void;compact?:boolean;
}){
  const items=calendar.clarifications??[];
  const [busy,setBusy]=useState('');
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
  if(!items.length)return null;
  async function send(item:Clarification, action:'confirm'|'defer'|'reset', body:Record<string,unknown>={}){
    if(busy)return;
    setBusy(item.id);setError('');setMessage('');
    try{
      await request(`${path}/clarifications/${encodeURIComponent(item.id)}`,{
        method:'POST',body:JSON.stringify({request_id:crypto.randomUUID(),action,remember:true,
          expected_revision:item.revision??0,...body}),
      });
      setMessage(action==='defer'?'Вопрос отложен.':action==='reset'?'Решение отменено.':'Решение сохранено; документ пересчитан.');
      onResolved();
    }catch(e){setError(errorMessage(e));}finally{setBusy('');}
  }
  return <section className="min-w-0 space-y-3" aria-label="Вопросы по документу">
    {!compact&&<div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="font-semibold">Требует вашего внимания · {items.length}</h3>
      <p className="text-xs text-muted">Ответы сохраняются отдельно; исходный Excel не изменяется.</p>
    </div>}
    {message&&<p role="status" className="text-sm text-emerald-300">{message}</p>}
    {error&&<p role="alert" className="text-sm text-rose-300">{error}</p>}
    <div className="space-y-3">
      {items.map(item=>{
        const kind=item.kind??item.id;
        const status=item.status??'open';
        const locked=status==='confirmed';
        const rows=(item.affected_rows??[]).map(row=>({row,op:ops.get(`${item.sheet??calendar.source}:${row}`)??ops.get(String(row))}));
        return <ClarificationCard key={item.id} item={item} kind={kind} status={status} locked={locked} rows={rows}
          busy={busy===item.id} onSend={(action,body)=>void send(item,action,body)}
          onReset={()=>void send(item,'reset')}/>;
      })}
    </div>
  </section>;
}

function ClarificationCard({item,kind,status,locked,rows,busy,onSend,onReset,onlyRows}:{
  item:Clarification;kind:string;status:string;locked:boolean;
  rows:{row:number;op?:Work}[];
  busy:boolean;
  onSend:(action:'confirm'|'defer',body:Record<string,unknown>)=>void;
  onReset:()=>void;
  onlyRows?:number[];
}){
  const [selected,select]=useState<number[]>(()=>onlyRows??defaultSelected(item));
  const [value,setValue]=useState('');
  const [unit,setUnit]=useState<'minutes'|'hours'>('minutes');
  const [frequency,setFrequency]=useState('');
  const [option,setOption]=useState(item.option??'');
  const [windowFrom,setWindowFrom]=useState('');
  const [windowTo,setWindowTo]=useState('');
  const needsRows=['duration','frequency','calendar'].includes(kind);
  const groups=useMemo(()=>{
    if(!needsRows)return [];
    const map=new Map<string,number[]>();
    for(const {row,op} of rows){
      const label=[op?.frequency||'Без периодичности',op?.kind||'Без вида ТО'].join(' · ');
      map.set(label,[...(map.get(label)||[]),row]);
    }
    return [...map.entries()];
  },[rows,needsRows]);
  const estimates=rows.map(r=>({row:r.row,estimate:r.op?.duration_estimate,title:r.op?.title}))
    .filter(x=>x.estimate?.explanation).slice(0,3);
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
    }else if(kind==='calendar'){
      if(windowFrom&&windowTo)body.window=[Number(windowFrom),Number(windowTo)];
      if(!body.window&&!option)return;
    }
    onSend('confirm',body);
  }
  const disabled=busy||(needsRows&&!selected.length);
  return <article className={`space-y-2 rounded-xl border p-4 text-sm ${status==='deferred'?'border-amber-400/30 bg-amber-400/5':'border-line bg-surface'}`}>
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div>
        <strong className="break-words">{item.title}</strong>
        {item.sheet&&<span className="ml-2 text-xs text-muted">лист «{item.sheet}»</span>}
      </div>
      <span className={`rounded px-2 py-0.5 text-xs ${status==='confirmed'||status==='inherited'?'bg-emerald-400/15 text-emerald-200':status==='deferred'?'bg-amber-400/15 text-amber-200':'bg-sky-400/15 text-sky-200'}`}>
        {statusLabel[status]??status}
      </span>
    </div>
    <p className="text-ink-soft">{item.detail}</p>
    {item.option&&<p className="text-xs text-accent">Выбрано: {item.option}</p>}
    {status==='inherited'&&<p className="text-xs text-sky-200">Применено сохранённое правило. Новый ответ подтвердит исключение для этого документа.</p>}
    {locked?<div className="text-xs text-muted">
      Решение уже применено. <button type="button" className="ml-1 text-accent underline" disabled={busy} onClick={onReset}>Изменить решение</button>
    </div>:<>
      {needsRows&&rows.length>0&&(onlyRows ? <p className="text-xs text-muted">
        Строка {onlyRows[0]} · {rows.find(r=>r.row===onlyRows[0])?.op?.title||'работа'}
      </p> : <div className="space-y-1">
        <div className="flex flex-wrap gap-1.5">
          <button type="button" className="rounded border border-line px-2 py-1 text-xs" onClick={()=>select(rows.map(r=>r.row))}>
            Выбрать все · {rows.length}
          </button>
          {rows.length>5&&<button type="button" className="rounded border border-line px-2 py-1 text-xs" onClick={()=>select([])}>Снять выбор</button>}
          {groups.length>1&&groups.map(([label,list])=><button key={label} type="button"
            className="rounded border border-line px-2 py-1 text-xs" onClick={()=>select(list)}>
            {label} · {list.length}
          </button>)}
        </div>
        <div className="max-h-44 space-y-1 overflow-auto rounded-lg border border-line/60 p-2">
          {rows.map(({row,op})=><label key={row} className="flex items-start gap-2">
            <input type="checkbox" checked={selected.includes(row)} disabled={busy}
              onChange={e=>select(e.target.checked?[...selected,row]:selected.filter(r=>r!==row))}/>
            <span>{row} · {op?.title||'строка'}{op?.frequency?` · ${op.frequency}`:''}{op?.minutes?` · ${op.minutes} мин`:''}</span>
          </label>)}
        </div>
      </div>)}
      {kind==='duration'&&<div className="flex flex-wrap items-end gap-2">
        <label className="text-xs">Длительность
          <input className="mt-1 block w-32 rounded-lg border border-line bg-canvas-soft p-2" inputMode="decimal"
            value={value} onChange={e=>setValue(e.target.value)} disabled={busy}/>
        </label>
        <label className="text-xs">Единица
          <select className="mt-1 block rounded-lg border border-line bg-canvas-soft p-2" value={unit}
            onChange={e=>setUnit(e.target.value as 'minutes'|'hours')} disabled={busy}>
            <option value="minutes">минуты</option><option value="hours">часы</option>
          </select>
        </label>
      </div>}
      {kind==='frequency'&&<label className="block text-xs">Периодичность
        <input className="mt-1 block w-48 rounded-lg border border-line bg-canvas-soft p-2"
          placeholder="например, 1/мес" value={frequency} onChange={e=>setFrequency(e.target.value)} disabled={busy}/>
        <span className="mt-1 flex flex-wrap gap-1">
          {['1/сутки','1/нед','1/мес','1/кв','1/год','2/год'].map(v=><button key={v} type="button"
            className="rounded border border-line px-1.5 py-0.5 text-xs" onClick={()=>setFrequency(v)}>{v}</button>)}
        </span>
      </label>}
      {kind==='calendar'&&<div className="flex flex-wrap items-end gap-2">
        <label className="text-xs">Окно с
          <input className="mt-1 block w-20 rounded-lg border border-line bg-canvas-soft p-2" type="number" min={1} max={31}
            value={windowFrom} onChange={e=>setWindowFrom(e.target.value)} disabled={busy}/>
        </label>
        <label className="text-xs">по
          <input className="mt-1 block w-20 rounded-lg border border-line bg-canvas-soft p-2" type="number" min={1} max={31}
            value={windowTo} onChange={e=>setWindowTo(e.target.value)} disabled={busy}/>
        </label>
      </div>}
      {(item.options??[]).length>0&&<fieldset className="space-y-1" disabled={busy}>
        <legend className="text-xs text-muted">Вариант</legend>
        {item.options.map(candidate=><label key={candidate} className="flex items-start gap-2">
          <input type="radio" name={`clarification-${item.id}`} checked={option===candidate} onChange={()=>setOption(candidate)}/>
          <span>{candidate}</span>
        </label>)}
      </fieldset>}
      {estimates.length>0&&<details className="text-xs text-muted">
        <summary className="cursor-pointer">Предварительные оценки: {estimates.length}</summary>
        <ul className="mt-1 space-y-1">{estimates.map(({row,estimate,title})=><li key={row}>
          Строка {row} · {title}: {estimate?.explanation}
          {estimate?.has_conflict&&' Обнаружено расхождение с другим источником.'}
        </li>)}</ul>
      </details>}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" disabled={disabled} onClick={confirm}>
          {kind==='unmarked'?'Подтвердить отсутствие отметок':'Подтвердить'}
        </Button>
        <Button size="sm" variant="secondary" disabled={busy} onClick={()=>onSend('defer',{option:'Отложить'})}>
          Отложить
        </Button>
        {status==='deferred'&&<Button size="sm" variant="ghost" disabled={busy} onClick={onReset}>Вернуть в работу</Button>}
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
  const inlineKinds=new Set(['duration','frequency','calendar']);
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
      setMessage(action==='defer'?'Отложено.':action==='reset'?'Решение отменено.':'Сохранено; документ пересчитан.');
      onResolved();
    }catch(e){setError(errorMessage(e));}finally{setBusyId('');}
  }
  return <details className="mt-2 rounded-xl border border-accent/30 bg-accent/[0.04] p-3 text-xs">
    <summary className="cursor-pointer font-medium text-accent">Указать данные в этой карточке</summary>
    <div className="mt-2 space-y-2">
      {message&&<p role="status" className="text-emerald-300">{message}</p>}
      {error&&<p role="alert" className="text-rose-300">{error}</p>}
      {items.map(item=><ClarificationCard key={item.id} item={item} kind={item.kind??item.id}
        status={item.status??'open'} locked={item.status==='confirmed'}
        rows={[{row,op}]} busy={busyId===item.id} onlyRows={[row]}
        onSend={(action,body)=>void send(item,action,body)} onReset={()=>void send(item,'reset')}/>)}
    </div>
  </details>;
}

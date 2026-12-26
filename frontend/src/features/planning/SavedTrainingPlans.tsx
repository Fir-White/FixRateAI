import {useState} from 'react';
import {Link,Navigate,useSearchParams} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button,buttonClassName} from '@/shared/ui/Button';

type Summary={analysis_id:string;revision:number;filename:string;month:string;state:'draft'|'approved'|'released';
  shift_count:number;job_count:number;order_count:number;first_start:string;stopped:boolean;assigned:boolean};
const stages={draft:'Черновик',approved:'Согласован',released:'Наряды сформированы'};

export function SavedTrainingPlans({home=false,resume=false,hub=false}:{home?:boolean;resume?:boolean;hub?:boolean}){
  const [offset,setOffset]=useState(0);
  const [params]=useSearchParams();
  const query=useApiQuery(()=>request<{items:Summary[];total:number;latest?:string;empty_site?:boolean}>(
    `/api/v1/maintenance/document-analyses?training=true&offset=${offset}`),
    [offset],undefined,`training:latest:${offset}`);
  if(resume){
    if(!query.data)return <p role="status">{query.error||'Открываем планирование…'}</p>;
    const saved=query.data.items[0];
    const analysis=saved?.analysis_id??query.data.latest;
    const next=new URLSearchParams({mode:'documents'});
    if(analysis)next.set('analysis',analysis);
    if(saved)next.set('trainingVersion',String(saved.revision));
    return <Navigate replace to={`/planning?${next}`}/>;
  }
  if(!offset&&query.data&&!query.data.items.length&&(query.data.empty_site||hub||(home&&!!query.data.latest))){
    const id=query.data.latest;
    return <section className="space-y-3 rounded-2xl border border-accent/30 bg-accent/5 p-5">
      <h2 className="text-xl font-semibold">{id?'Документы загружены — график ещё не сформирован':'Подготовьте объект к обслуживанию'}</h2>
      <p>{id?'Откройте документ, проверьте найденные работы и замечания, затем сформируйте график на месяц.':'Загрузите одну или несколько книг Excel. Система покажет работы и подготовит график по известным сведениям.'}</p>
      <Link className={buttonClassName(id?'primary':'secondary')} to={id?`/documents?analysis=${id}`:'/documents'}>
        {id?'Открыть документ и сформировать график':'Загрузить документы объекта'}</Link>
    </section>;
  }
  if(!query.data?.items?.length)return offset?<Button onClick={()=>setOffset(0)}>К последним планам</Button>:null;
  const {items:rawItems,total}=query.data;
  // Show only the latest active plan per workbook+month so old superseded drafts don't clutter the list
  const seenKeys=new Set<string>();
  const items=rawItems.filter(plan=>{
    const key=`${plan.filename}::${plan.month}`;
    if(seenKeys.has(key))return false;
    seenKeys.add(key);
    return true;
  });
  if(hub&&!offset&&items.length===1&&!params.toString()&&!items[0].stopped){
    const plan=items[0];
    return <Navigate replace to={`/planning?mode=documents&analysis=${plan.analysis_id}&trainingVersion=${plan.revision}&tab=plan`}/>;
  }
  return <section aria-label="Планы ТО из Excel" className="min-w-0 space-y-3">
    {items.slice(0,home?1:10).map(plan=>{
      const month=new Date(`${plan.month}-01T12:00`).toLocaleDateString('ru-RU',{month:'long',year:'numeric'});
      return <article key={plan.analysis_id} className="flex min-w-0 flex-wrap items-center justify-between gap-4 rounded-2xl border border-accent/30 bg-accent/5 px-5 py-4">
        <div className="min-w-0 space-y-1">
          <p className="text-xs font-semibold text-accent">План ТО · v{plan.revision} · {plan.stopped?'Только просмотр':plan.assigned?'Выдан исполнителям':stages[plan.state]}</p>
          <h2 className="text-lg font-semibold first-letter:uppercase">{month} · {plan.shift_count} смен · {plan.order_count?`${plan.order_count} нарядов`:`${plan.job_count} работ`}</h2>
          <p className="break-words text-xs text-muted">{plan.filename} · старт {plan.first_start.slice(0,10).split('-').reverse().join('.')} в {plan.first_start.slice(11,16)}</p>
        </div>
        <Link className={buttonClassName('secondary')} to={`/planning?mode=documents&analysis=${plan.analysis_id}&trainingVersion=${plan.revision}`}>Открыть план ТО</Link>
      </article>;
    })}
    {home&&items.length>1&&<Link className="text-sm text-accent underline" to="/planning?plans=all">Все планы ТО ({items.length})</Link>}
    {!home&&total>10&&items.length>=10&&<div className="flex items-center gap-2">
      <Button size="sm" variant="secondary" disabled={!offset} onClick={()=>setOffset(offset-10)}>Назад</Button>
      {offset+1}–{offset+items.length} из {total}
      <Button size="sm" variant="secondary" disabled={offset+10>=total} onClick={()=>setOffset(offset+10)}>Далее</Button>
    </div>}
  </section>;
}

import {useState} from 'react';
import {Link,Navigate} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button,buttonClassName} from '@/shared/ui/Button';

type Summary={analysis_id:string;revision:number;filename:string;month:string;state:'draft'|'approved'|'released';
  shift_count:number;job_count:number;order_count:number;first_start:string;stopped:boolean;assigned:boolean};
const stages={draft:'Черновик',approved:'Согласован',released:'Учебные наряды созданы'};

export function SavedTrainingPlans({home=false,resume=false}:{home?:boolean;resume?:boolean}){
  const [offset,setOffset]=useState(0);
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
  if(!offset&&!query.data?.items?.length&&query.data?.empty_site){
    const id=query.data.latest;
    return <section className="space-y-3 rounded-2xl border border-accent/30 bg-accent/5 p-5">
      <h2 className="text-xl font-semibold">{id?'Документы загружены':'Подготовьте объект к обслуживанию'}</h2>
      <p>{id?'Проверьте найденные работы и исключения перед расчётом.':'Начните с графика ТО, перечня оборудования или регламентов в Excel.'}</p>
      <Link className={buttonClassName('secondary')} to={`/planning?mode=documents${id?`&analysis=${id}`:''}`}>
        {id?'Продолжить подготовку':'Загрузить документы объекта'}</Link>
    </section>;
  }
  if(!query.data?.items?.length)return offset?<Button onClick={()=>setOffset(0)}>К последним планам</Button>:null;
  const {items,total}=query.data;
  return <section aria-label="Учебные планы из Excel" className="min-w-0 space-y-3">
    {items.slice(0,home?1:10).map(plan=>{
      const month=new Date(`${plan.month}-01T12:00`).toLocaleDateString('ru-RU',{month:'long',year:'numeric'});
      return <article key={plan.analysis_id} className="flex min-w-0 flex-wrap items-center justify-between gap-4 rounded-2xl border border-accent/30 bg-accent/5 p-4">
        <div className="min-w-0 space-y-1">
          <p className="text-xs font-semibold text-accent">Учебный план из Excel · v{plan.revision} · {plan.stopped?'Только просмотр':stages[plan.state]}</p>
          <h2 className="text-lg font-semibold first-letter:uppercase">{month} · {plan.shift_count} смен · {plan.order_count?`нарядов: ${plan.order_count}`:`работ: ${plan.job_count}`}</h2>
          <p className="break-words text-sm text-ink-soft">{plan.filename}</p>
          <p className="text-sm text-muted">Начало: {plan.first_start.slice(0,10).split('-').reverse().join('.')} в {plan.first_start.slice(11,16)}. {plan.assigned?'Учебные задания выданы исполнителям.':'Рабочие задания сотрудникам не выдавались.'}</p>
        </div>
        <Link className={buttonClassName('secondary')} to={`/planning?mode=documents&analysis=${plan.analysis_id}&trainingVersion=${plan.revision}`}>Открыть учебный план</Link>
      </article>;
    })}
    {home&&total>1&&<Link className="text-sm text-accent underline" to="/planning">Все учебные планы ({total})</Link>}
    {!home&&total>10&&<div className="flex items-center gap-2">
      <Button size="sm" variant="secondary" disabled={!offset} onClick={()=>setOffset(offset-10)}>Назад</Button>
      {offset+1}–{offset+items.length} из {total}
      <Button size="sm" variant="secondary" disabled={offset+10>=total} onClick={()=>setOffset(offset+10)}>Далее</Button>
    </div>}
  </section>;
}

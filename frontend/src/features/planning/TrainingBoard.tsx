import {useRef,useState} from 'react';
import {useSearchParams} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button,buttonClassName} from '@/shared/ui/Button';
import type {Calendar} from './SourceCalendar';

type Job={id:string;day:number;start:string;end:string;offset:number;duration:number;worker:number;
  locked:boolean;order?:string;title:string;kind:string;minutes:number;row:number;window:number[];period:string;points?:number[]};
type Action='calculate'|'move'|'unlock'|'approve'|'release'|'revise'|'assign';
type Plan={revision:number;replaced:boolean;stopped:boolean;state:'empty'|'draft'|'approved'|'released';jobs:Job[];loads:number[];order_count:number;
  roster_key?:string;action?:Action;change?:{previous:string;current:string;row:number};history:{revision:number;action:Action}[]};
const labels={empty:'Исходный график',draft:'Черновик',approved:'Согласован',released:'Наряды созданы'};
const actions={calculate:'Расчёт',move:'Перенос',unlock:'Снято закрепление',approve:'Согласование',release:'Учебные наряды',revise:'Новый черновик',assign:'Выдано исполнителям'};
const num=(n:number)=>n.toLocaleString('ru-RU',{maximumFractionDigits:2});
const short=(s:string)=>`${s.slice(8,10)}.${s.slice(5,7)} ${s.slice(11)}`;
const clock=(minute:number)=>`${String(Math.floor((minute+480)%1440/60)).padStart(2,'0')}:${String(minute%60).padStart(2,'0')}`;
const employee=(n:number)=>`Сотрудник ${n}`;
const field='min-w-0 rounded-lg border border-line bg-transparent px-2 py-2 text-sm text-ink';
const panel='min-w-0 rounded-2xl border border-line bg-white/[0.02] p-4';

export function TrainingBoard({source,path,works}:{source:Calendar;path:string;works?:React.ReactNode}){
  const [params,setParams]=useSearchParams();
  const rev=Number(params.get('trainingVersion'))||0;
  const [refresh,reload]=useState(0);
  const [selected,select]=useState(1);
  const query=useApiQuery(()=>request<Plan>(path+(rev?`?revision=${rev}`:'')),[path,rev,refresh]);
  const plan=query.data;
  if(!plan)return <div role="status">{query.error||'Открываем план…'}{query.error&&<Button onClick={()=>{
    const next=new URLSearchParams(params);next.delete('trainingVersion');setParams(next);reload(n=>n+1);
  }}>Последняя версия</Button>}</div>;
  return <>{!plan.revision?works:null}<Board key={`${path}:${rev}:${plan.revision}`} source={source} path={path} plan={plan} selected={selected} select={select} reload={()=>reload(n=>n+1)}/>
    {!!plan.revision&&<details><summary className="cursor-pointer">Состав работ · вне графика: {source.excluded.length}</summary>{works}</details>}</>;
}

function Board({source,path,plan,reload,selected,select}:{source:Calendar;path:string;plan:Plan;reload:()=>void;selected:number;select:(n:number)=>void}){
  const [params,setParams]=useSearchParams();
  const [editor,edit]=useState<{job:Job;day:number;time:string}|null>(null);
  const [confirm,ask]=useState<Action|null>(null);
  const [busy,setBusy]=useState(false);
  const [failure,fail]=useState('');
  const key=useRef({intent:'',id:''});
  function version(v:number){
    const next=new URLSearchParams(params);
    if(v)next.set('trainingVersion',String(v));else next.delete('trainingVersion');
    setParams(next);ask(null);edit(null);fail('');
  }
  async function save(action:Action,extra:Record<string,unknown>={}){
    if(!plan||busy)return;
    const body={action,expected_revision:plan.revision,roster_key:action==='assign'?plan.roster_key:undefined,...extra};
    const intent=JSON.stringify(body);
    if(key.current.intent!==intent)key.current={intent,id:crypto.randomUUID()};
    setBusy(true);fail('');
    try{
      const result=await request<{revision:number}>(path,{method:'POST',body:JSON.stringify({...body,request_id:key.current.id})});
      if(action==='move'&&editor)select(editor.day);
      version(result.revision);
      reload();
    }catch(e){fail(e instanceof Error?e.message:'Не удалось сохранить. Повторите действие.');}
    finally{setBusy(false);}
  }
  const latest=plan.history[0]?.revision??0;
  const historical=plan.revision!==latest;
  const readOnly=plan.replaced||plan.stopped||plan.action==='assign';
  const draft=plan.state==='draft'&&!historical&&!readOnly;
  const day=source.days[selected-1];
  const loads=plan.revision?plan.loads:source.days.map(d=>d.minutes);
  const jobs=plan.jobs.filter(j=>j.day===selected);
  const month=new Date(`${source.month}-01T12:00:00`);
  const dateName=month.toLocaleDateString('ru-RU',{month:'long',year:'numeric'});
  const lead=(month.getDay()+6)%7;
  const tasks=new Map(source.tasks.map(t=>[t.row,t]));
  const total=loads.reduce((a,b)=>a+b,0);
  const next=plan.state==='empty'?'calculate':draft?'approve':plan.state==='approved'?'release':plan.roster_key?'assign':'revise';
  const button={calculate:'Сформировать план ТО',approve:'Согласовать план',release:'Создать учебные наряды',revise:'Новый черновик',assign:'Выдать учебные задания'};
  const message={calculate:'CP-SAT перераспределит работы в исходных окнах. Ручные закрепления сохранятся.',
    approve:'Согласовать расчёт, разделение комплекса по точкам и учебные границы дня и ночи? Для правок понадобится новый черновик.',
    release:`Сформировать ${plan.jobs.length} учебных нарядов? Они останутся в этой версии, без уведомлений и реальных назначений.`,
    assign:`Выдать ${plan.jobs.length} заданий трём учебным исполнителям объекта? Задания появятся в их рабочем дне. Отменить выдачу сменой версии нельзя.`,
    revise:'Сохранить новый черновик на основе этой версии? Предыдущая версия останется в истории.',
    move:'',unlock:''};
  const error=failure&&<div role="alert" className="text-sm text-rose-300">{failure} <Button size="sm" variant="ghost"
    onClick={()=>{version(0);reload();}}>Обновить</Button></div>;
  return <section aria-label="Учебный план ТО" className="space-y-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
          <span className="rounded-full bg-accent/10 px-3 py-1 text-accent">Учебный режим</span>
          <span role="status">{labels[plan.state]}{plan.revision>0&&` · v${plan.revision}`}</span>
        </div>
        <h3 className="mt-2 break-words text-2xl font-semibold first-letter:uppercase">{dateName}</h3>
        <p className="text-sm text-muted">{source.system} · смены 08:00–08:00 · {source.timezone}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {plan.revision>0&&<>
          <select className={field} aria-label="Версии плана" disabled={busy||!!editor} value={plan.revision} onChange={e=>version(Number(e.target.value))}>
            {historical&&!plan.history.some(h=>h.revision===plan.revision)&&<option value={plan.revision}>v{plan.revision}</option>}
            {plan.history.map(h=><option key={h.revision} value={h.revision}>v{h.revision} · {actions[h.action]}</option>)}
          </select>
          <a className={buttonClassName('secondary')} href={`${path}/export.xlsx?revision=${plan.revision}`}>Скачать Excel</a>
        </>}
        {historical?<Button onClick={()=>version(0)}>К последней версии</Button>:!readOnly&&<>
          {draft&&<Button variant="secondary" disabled={busy||!!editor} onClick={()=>ask('calculate')}>Оптимизировать</Button>}
          {plan.state==='approved'&&<Button variant="secondary" disabled={busy} onClick={()=>ask('revise')}>Исправить</Button>}
          <Button disabled={busy||!!editor} onClick={()=>next==='calculate'?void save('calculate'):ask(next)}>
            {busy?'Сохраняем…':button[next]}</Button>
        </>}
      </div>
    </div>
    {plan.action==='assign'&&<p role="status" className="text-accent">Учебные задания выданы. Исполнители могут открыть их в рабочем дне.</p>}
    {plan.replaced&&<p role="status">Книга заменена. Сохранённый план доступен только для чтения.</p>}
    {plan.stopped&&<p role="status">Анализ остановлен. Сохранённый план доступен только для чтения.</p>}
    {confirm&&!historical&&!readOnly&&<div className={`${panel} space-y-3`} role="group" aria-label="Подтверждение">
      <p>{message[confirm]}</p><Button disabled={busy} onClick={()=>void save(confirm)}>Подтвердить</Button>
      <Button variant="ghost" disabled={busy} onClick={()=>ask(null)}>Отмена</Button></div>}
    {!editor&&error}
    {plan.change&&<p className="text-sm text-accent">Строка {plan.change.row}: {short(plan.change.previous)} → {short(plan.change.current)}</p>}
    <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
      {[[plan.order_count?'Учебных нарядов':'Выполнений',plan.order_count||source.count],
        [plan.revision?'Занято по плану':'Норма по книге',`${num(total/60)} ч`],
        ['Пик смены',`${num(Math.max(...loads))} / ${source.capacity} мин`],['Резерв смены',`${source.reserve} мин`]].map(([title,value])=>
        <div key={title} className="rounded-xl bg-white/[0.045] px-3 py-3"><p className="text-xs text-muted">{title}</p>
          <p className="mt-1 text-lg font-semibold tabular-nums">{value}</p></div>)}
    </div>
    <p className="text-sm text-ink-soft">{plan.revision?'Время округлено вверх до минуты. Выберите смену и откройте работу для просмотра.':
      'Сформируйте план, чтобы получить время каждой работы и распределение по трём условным сотрудникам. Первая версия сохранится автоматически.'}
      {' '}День 08–20, ночь 20–08 — учебное допущение. Производственные наряды не создаются.</p>
    <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(22rem,0.9fr)_minmax(0,1.1fr)]">
      <div className={`${panel} space-y-3`}>
        <h4 className="font-semibold">Нагрузка по сменам</h4>
        <div className="grid grid-cols-7 gap-1 text-center text-xs">
          {['Пн','Вт','Ср','Чт','Пт','Сб','Вс'].map(s=><span className="pb-1 text-muted" key={s}>{s}</span>)}
          {source.days.map((d,i)=><button key={d.date} type="button" disabled={busy||!!editor} onClick={()=>select(i+1)}
            aria-label={`Смена ${i+1}, ${employee(d.worker)}, ${num(loads[i])} мин`} aria-pressed={i+1===selected}
            style={i===0?{gridColumnStart:lead+1}:undefined}
            className="min-h-12 min-w-0 rounded-lg border border-transparent bg-white/[0.04] px-1 py-2 text-sm hover:border-line-strong aria-pressed:border-accent aria-pressed:bg-accent/10 aria-pressed:text-accent">
            {i+1}<span className="mt-1 block h-1 overflow-hidden rounded-full bg-white/10">
              <span className={`block h-full rounded-full ${loads[i]>source.capacity?'bg-rose-400':loads[i]>source.capacity*.9?'bg-amber-400':'bg-accent'}`}
                style={{width:`${Math.min(100,loads[i]*100/source.capacity)}%`}}/></span>
          </button>)}
        </div>
        <p className="text-xs text-muted">Полоска — доля фонда ТО. Жёлтая — занято более 90%.</p>
        <div className="border-t border-line pt-3">
          {[1,2,3].map(n=>{
            const shifts=source.days.map((d,i)=>d.worker===n?i:-1).filter(i=>i>=0);
            return <div key={n} className="flex flex-wrap items-center justify-between gap-1 py-2 text-sm">
              <span className={day.worker===n?'font-semibold text-accent':''}>{employee(n)}</span>
              <span className="text-muted">{shifts.length} смен · {num(shifts.reduce((a,i)=>a+loads[i],0)/60)} ч</span></div>;
          })}
        </div>
      </div>
      <div className={panel}>
        <div className="flex flex-wrap justify-between gap-2 border-b border-line pb-3">
          <h4 className="font-semibold">{day.date.split('-').reverse().join('.')} · {employee(day.worker)}</h4>
          <span className="text-sm text-accent">{num(loads[selected-1])} из {source.capacity} мин</span>
        </div>
        {!plan.revision&&day.jobs.map((j,i)=><div className="border-b border-line py-3 last:border-0" key={i}>
          <p className="text-xs font-semibold text-accent">{j.period} · {num(j.minutes)} мин · {tasks.get(j.row)?.kind}</p>
          <p className="mt-1 break-words text-sm">{tasks.get(j.row)?.title}</p>
          {j.points&&<p className="text-xs text-muted">Точки {j.points.join(', ')}</p>}</div>)}
        {jobs.map(j=><details key={`${plan.revision}:${j.id}`} className="border-b border-line py-3 last:border-0">
          <summary className="cursor-pointer break-words">
            <span className="font-semibold tabular-nums text-accent">{j.start.slice(11)}–{j.end.slice(11)}</span>
            <span className="text-xs text-muted"> {j.end.slice(0,10)!==day.date?'(+1) ':''}· {j.kind} · {j.duration} мин {j.locked?' · закреплено':''}</span>
            <span className="mt-1 block text-sm">{j.title}</span>
            {j.order&&<span className="text-xs text-accent">Наряд {j.order}</span>}
          </summary>
          <div className="mt-2 space-y-2 text-sm">
            <p className="text-muted">{j.period} · числа {j.window.join('–')} · норма {num(j.minutes)} мин · строка {j.row}</p>
            {j.order&&<p>Учебный наряд · {employee(j.worker)} · {short(j.start)} — {short(j.end)}</p>}
            <ul className="list-inside list-disc break-words text-xs text-ink-soft">
              {tasks.get(j.row)?.parts.filter(p=>!j.points||j.points.includes(p.row)).map(p=><li key={p.row}>{p.row}. {p.title}</li>)}</ul>
            {draft&&<div className="flex gap-2">
              <Button size="sm" variant="secondary" disabled={busy||!!editor||!!confirm}
                onClick={()=>edit({job:j,day:j.day,time:clock(j.offset)})}>Перенести</Button>
              {j.locked&&<Button size="sm" variant="ghost" disabled={busy||!!editor||!!confirm}
                onClick={()=>void save('unlock',{job_id:j.id})}>Снять закрепление</Button>}
            </div>}
          </div>
        </details>)}
        {editor&&draft&&<div className="mt-3 space-y-3 rounded-xl border border-accent p-3" role="group" aria-label="Перенос работы">
          <p className="text-sm font-semibold">{editor.job.title}</p>
          <div className="flex flex-wrap gap-3 text-sm">
            <label>Смена <select autoFocus className={field} value={editor.day} onChange={e=>edit({...editor,day:Number(e.target.value)})}>
              {source.days.map((d,i)=>i+1>=editor.job.window[0]&&i+1<=editor.job.window[1]&&
                <option key={i} value={i+1}>{i+1} · {employee(d.worker)}</option>)}</select></label>
            <label>Начало <input className={field} type="time" value={editor.time} onChange={e=>edit({...editor,time:e.target.value})}/></label>
          </div>
          <p className="text-xs text-muted">До 08:00 — следующие сутки. При оптимизации перенос сохранится.</p>
          {error}
          <Button size="sm" disabled={busy||!editor.time} onClick={()=>void save('move',{job_id:editor.job.id,day:editor.day,time:editor.time})}>Сохранить версию</Button>
          <Button variant="ghost" size="sm" disabled={busy} onClick={()=>{edit(null);fail('');}}>Отмена</Button>
        </div>}
      </div>
    </div>
    <details className={panel}>
      <summary className="cursor-pointer font-semibold">Основание расчёта и замечания</summary>
      <div className="mt-3 space-y-2 break-words text-sm">
        <p>{source.source} · {source.parameters} · {source.roster}</p><p className="break-all text-xs text-muted">SHA-256: {source.sha256}</p>
        {source.review.map(r=><p key={r}>{r}</p>)}
        {source.split.length>0&&<p>Работы разделены по точкам внутри окна: строки {source.split.join(', ')}.</p>}
      </div>
    </details>
  </section>;
}

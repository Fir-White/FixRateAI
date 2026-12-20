import {useState,type ReactNode} from 'react';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Callout} from '@/shared/ui/Callout';
import {TrainingBoard} from './TrainingBoard';

type Job={row:number;minutes:number;period:string;window:[number,number];points?:number[]};
type Part={row:number;title:string;hours:string};
export type Work={row:number;title:string;section?:string;kind?:string;frequency?:string;sheet?:string;minutes?:number;
  normalized_kind?:string;section_cell?:string;issues?:string[];missing?:string[];windows?:[number,number][];
  marks?:{column:string;value:string}[];operation_id?:string;binding_ids?:string[];
  readiness?:{recognized:boolean;complete:boolean;calendar:string;period:string;load:boolean;planning:boolean;assignment:string;release:boolean;released?:boolean};
  category?:string;category_source?:string;point_rows?:number[];point_source?:string;
  month_marks?:{month:number;cell:string;value:string}[];
  reason?:string;end?:number;source?:string;title_cell?:string;parts?:Part[]};
type Task=Work&{section:string;kind:string;frequency:string;source:string;title_cell?:string;parts:Part[]};
export type ScenarioMeta={unconfirmed:boolean;year:number;month:number;explicit_year:boolean;
  shift_hours:string;to_share:string;shift_begin:string;shift_end:string};
export type Calendar={month:string;system:string;system_id?:string;registered_count?:number;registry_issue?:string;
  fields?:{duration:string;frequency?:string;kind?:string;unit:'minutes'|'hours';days:string[]};
  source:string;parameters:string;roster:string|null;
  training:boolean;timezone:string;sha256:string;scenario?:ScenarioMeta;
  capacity:number;reserve:number;count:number;minutes:number;overload:number;split:number[];review:string[];tasks:Task[];
  days:{date:string;minutes:number;shift:string|null;jobs:Job[];worker:number}[];
  excluded:Work[]};
const num=(n:number)=>n.toLocaleString('ru-RU',{maximumFractionDigits:2});

export function WorkList({plan}:{plan:Calendar}){
  const [filter,choose]=useState(0);
  const [limit,show]=useState(12);
  const rows=filter===1?plan.tasks:filter===2?plan.excluded:[...plan.tasks,...plan.excluded];
  return <section aria-label="Работы из документа" className="min-w-0 space-y-3 rounded-2xl border border-line p-4">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div>
        <h3 className="text-lg font-semibold">Работы из документа</h3>
        {plan.system&&<p className="text-sm text-accent">{plan.system}{plan.source?` · лист «${plan.source}»`:''}</p>}
      </div>
      {typeof plan.registered_count==='number'&&plan.registered_count>0&&
        <span className="rounded-full border border-accent/30 bg-accent/10 px-3 py-1 text-xs font-semibold text-accent">
          В БД объекта: {plan.registered_count} шабл. ТО
        </span>}
    </div>
    {!!plan.days.length&&<p className="text-sm text-muted">Строки объединены в комплексы без умножения норм по вложенным точкам. Выполнений по отметкам за месяц: <strong>{plan.count}</strong> ({num((plan.minutes||0)/60)} ч).</p>}
    {!plan.days.length&&<p>Распознаны работы без календаря. Для расчёта нужны даты, смены и доступный фонд времени.</p>}
    {plan.registry_issue&&<Callout tone="warning">{plan.registry_issue}</Callout>}
    {plan.review&&plan.review.length>0&&<details className="rounded-xl border border-amber-400/30 bg-amber-400/5 p-3 text-sm" open>
      <summary className="cursor-pointer font-semibold text-amber-200">Замечания и допущения разбора ({plan.review.length})</summary>
      <ul className="mt-2 list-inside list-disc space-y-1 text-ink-soft">
        {plan.review.map(note=><li key={note}>{note}</li>)}
      </ul>
    </details>}
    <div className="flex flex-wrap gap-2">
      {['Все работы','В графике','Вне графика'].map((name,i)=><button key={name} type="button"
        aria-pressed={filter===i} onClick={()=>{choose(i);show(12);}}
        className="rounded-lg border border-line px-3 py-2 text-sm aria-pressed:border-accent aria-pressed:text-accent">
        {name} · {[plan.tasks.length+plan.excluded.length,plan.tasks.length,plan.excluded.length][i]}</button>)}
    </div>
    {rows.slice(0,limit).map(row=>{
      const nested=row.parts&&row.parts.length>1?row.parts:[];
      return <div key={`${row.sheet??plan.source}:${row.row}`} className="grid gap-x-5 gap-y-1 break-words border-t border-line pt-2.5 text-sm sm:grid-cols-[2fr_1fr_1fr]">
        <div>
          <strong>{row.title||'Название не определено'}</strong>
          {row.section&&<p className="text-xs text-ink-soft">{row.section}</p>}
          <p className="text-xs text-muted">
            {row.sheet??plan.source} · {row.end&&row.end!==row.row?`строки ${row.row}–${row.end}`:`строка ${row.row}`}
            {row.title_cell?` (${row.title_cell}${row.source?`, ${row.source}`:''})`:''}
            {' · '}{row.kind||'Вид ТО не указан'}
          </p>
          {nested.length>0&&<details className="mt-1 text-xs text-ink-soft">
            <summary className="cursor-pointer text-accent">Точки и подпункты комплекса ({nested.length})</summary>
            <ul className="mt-1 space-y-0.5 pl-2">
              {nested.map(p=><li key={p.row}>стр. {p.row}: {p.title}{p.hours?` · ${p.hours} ч`:''}</li>)}
            </ul>
          </details>}
        </div>
        <span>{row.frequency||'Периодичность не указана'}</span>
        <span>{row.minutes?`${num(row.minutes)} мин`:'Время не указано'}</span>
        {row.reason&&<p className="text-amber-300 sm:col-span-3">{row.reason}</p>}
      </div>;
    })}
    {rows.length>limit&&<button className="py-2 text-sm text-accent" onClick={()=>show(n=>n+30)}>Показать ещё · осталось {rows.length-limit}</button>}
  </section>;
}

function Month({plan}:{plan:Calendar}){
  const [index,select]=useState(0);
  const day=plan.days[index];
  const tasks=new Map(plan.tasks.map(t=>[t.row,t]));
  const month=new Date(`${plan.month}-01T12:00:00`).toLocaleDateString('ru-RU',{month:'long',year:'numeric'});
  return <section className="min-w-0 space-y-3 rounded-xl border border-line p-3" aria-label="График по книге">
    <h4 className="text-lg font-semibold">Предварительный график · {month}</h4>
    <p>{plan.system} · комплексов: {plan.tasks.length} · выполнений: {plan.count}</p>
    <p>Нагрузка: <strong>{num(plan.minutes/60)} ч</strong> за месяц. На смену: {num(plan.capacity)} мин ТО и {num(plan.reserve)} мин резерва.</p>
    <p className="text-sm text-muted">По отметкам Excel, без назначения сотрудников и выпуска нарядов. Даты внутри диапазонов предложены по нагрузке.</p>
    {plan.overload>0&&<Callout tone="warning">Смен с превышением фонда: {plan.overload}.</Callout>}
    {plan.split.length>0&&<p>Предложено разделить по точкам внутри одного окна: строки {plan.split.join(', ')}. Требуется согласование.</p>}
    {plan.review.map(note=><p key={note} className="text-sm">{note}</p>)}
    <div className="grid grid-cols-4 gap-1 sm:grid-cols-7" role="group" aria-label="Число и минуты ТО">
      {plan.days.map((d,i)=><button type="button" key={d.date} aria-pressed={index===i} onClick={()=>select(i)}
        aria-label={`${i+1}, ${month}, ${num(d.minutes)} мин ТО`}
        className="min-w-0 rounded-lg border border-line py-2 aria-pressed:border-accent aria-pressed:text-accent">
        <strong>{i+1}</strong><span className="block text-xs">{num(d.minutes)}{d.minutes>plan.capacity?' !':''}</span>
      </button>)}
    </div>
    <p className="text-xs text-muted">Под числом — минуты ТО за смену. Выберите день, чтобы посмотреть работы.</p>
    <p role="status" className="font-semibold">{day.date.split('-').reverse().join('.')} · {day.shift} · {num(day.minutes)} из {num(plan.capacity)} мин</p>
    {!day.jobs.length&&<p>Нет работ по отметкам книги.</p>}
    {day.jobs.map((job,i)=>{
      const task=tasks.get(job.row)!;
      const [first,last]=job.window;
      return <details key={`${day.date}:${i}`} className="break-words border-t border-line pt-2">
        <summary className="cursor-pointer">
          <strong>{job.period==='окно'?(first===last?'По дате':`Окно ${first}–${last}`):job.period} · {task.kind} · {num(job.minutes)} мин</strong>
          <span className="block">{task.title}</span>
          {job.points&&<span>Точки: строки {job.points.join(', ')}</span>}
        </summary>
        <p className="mt-2 text-sm text-muted">{task.section} · {task.frequency} · {plan.source}, {task.title_cell??`B${task.row}`}, {task.source}</p>
        <ul>{task.parts.filter(p=>!job.points||job.points.includes(p.row)).map(p=><li key={p.row}>
          {p.row}. {p.title}{p.hours&&` · ${p.hours} ч`}</li>)}</ul>
      </details>;
    })}
    <details><summary className="cursor-pointer">Не включено в график: {plan.excluded.length}</summary>
      <p>Отсутствие отметки не отменяет обязательства по регламенту.</p>
      {plan.excluded.map(t=><p key={`${t.sheet??plan.source}:${t.row}`} className="break-words">{t.row}. {t.title} — {t.reason}</p>)}
    </details>
    <p className="text-xs text-muted">Источники: { [plan.source,plan.parameters,plan.roster].filter(Boolean).join(' · ') }</p>
  </section>;
}

export function SourceCalendar({path,children}:{path:string;children:ReactNode}){
  const [calendarNonce,setCalendarNonce]=useState(0);
  const query=useApiQuery(()=>request<{calendar:Calendar|null}>(`${path}/source-calendar`),[path,calendarNonce]);
  if(query.status==='loading'&&!query.data)return <p role="status">Проверяем календарные отметки…</p>;
  if(!query.data?.calendar)return <>{query.error&&<p role="alert">{query.error}</p>}{children}</>;
  const plan=query.data.calendar;
  return <>{plan.training?<TrainingBoard source={plan} path={`${path}/training-plan`} works={<WorkList plan={plan}/>}
    onScenarioChanged={()=>setCalendarNonce(n=>n+1)}/>:
    <><WorkList plan={plan}/>{!!plan.days.length&&<Month plan={plan}/>}</>}
    <details><summary className="cursor-pointer">Распознавание и расчёт по утверждённым регламентам</summary>
      <div className="mt-3 space-y-3">{children}</div>
    </details></>;
}

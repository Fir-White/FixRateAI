import {useEffect,useState} from 'react';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {Button} from '@/shared/ui/Button';
import type {Calendar} from './SourceCalendar';

type Scenario={workers:number;capacity_per_shift:number;capacity_per_day:number;days:number;
  known_required_minutes:number;available_minutes:number;peak_day_minutes:number;peak_day_date:string|null;
  peak_percent:number|null;overloaded_days:number;overloaded_dates:string[];deficit_minutes:number;
  deficit_hours:number;crew_deficit?:number;sufficient_known:boolean;required_workers_lower_bound:number|null};
type Staffing={month:string;source:string;capacity:number;reserve:number;workers:number;
  available_workers:number;roster_count:number;known_minutes:number;known_hours:number;
  unknown_operations:number;blocked_operations?:number;unknown_without_calendar:number;
  unknown_rows:{row:number;title?:string;kind?:string;frequency?:string;reason?:string}[];
  blocked_rows?:{row:number;title?:string;kind?:string;frequency?:string;reason?:string;minutes?:number}[];
  unknown_note:string;current:Scenario;scenarios:Scenario[];lower_bound_note:string|null};

const num=(value:number)=>value.toLocaleString('ru-RU',{maximumFractionDigits:2});
const hours=(minutes:number)=>`${num(minutes/60)} ч`;

export function StaffingPanel({calendar,path}:{calendar:Calendar;path:string}){
  const initial=calendar.workers?.length||calendar.worker_count||1;
  const [workers,setWorkers]=useState(String(initial));
  const [capacity,setCapacity]=useState('');
  const [submitted,setSubmitted]=useState({workers:initial,capacity:''});
  useEffect(()=>{setWorkers(String(initial));setSubmitted(prev=>({...prev,workers:initial}));},[initial]);
  const url=`${path}/staffing?workers=${submitted.workers}${submitted.capacity?`&capacity_minutes=${submitted.capacity}`:''}`;
  const query=useApiQuery(()=>request<Staffing>(url),[url]);
  const data=query.data;
  function apply(count:number){setWorkers(String(count));setSubmitted(prev=>({...prev,workers:count}));}
  return <section className="min-w-0 space-y-3 rounded-2xl border border-line p-4" aria-label="Хватит ли сотрудников">
    <div className="space-y-1">
      <h3 className="text-base font-semibold">Нагрузка и численность</h3>
      <p className="text-xs text-muted">Проверка без изменения действующего плана: нагрузка по сменам, дефицит и известная/неизвестная трудоёмкость.</p>
    </div>
    <form className="flex flex-wrap items-end gap-2" onSubmit={event=>{
      event.preventDefault();
      const count=Math.max(1,Math.min(100,Number(workers)||1));
      const cap=capacity?String(Math.max(1,Math.min(1440,Number(capacity)))):'';
      setSubmitted({workers:count,capacity:cap});
    }}>
      <label className="text-xs">Сотрудников
        <input className="mt-1 block w-24 rounded-lg border border-line bg-canvas-soft p-2" type="number" min={1} max={100}
          value={workers} onChange={event=>setWorkers(event.target.value)}/>
      </label>
      <label className="text-xs">Плановый фонд смены, мин
        <input className="mt-1 block w-32 rounded-lg border border-line bg-canvas-soft p-2" type="number" min={1} max={1440}
          placeholder={String(calendar.capacity)} value={capacity} onChange={event=>setCapacity(event.target.value)}/>
      </label>
      <Button type="submit" size="sm">Проверить</Button>
    </form>
    {query.status==='loading'&&<p role="status" className="text-sm text-muted">Считаем нагрузку…</p>}
    {query.status==='error'&&<p role="alert" className="text-sm text-rose-300">{query.error}</p>}
    {data&&<>
      <div className="grid gap-2 sm:grid-cols-4">
        <div className="rounded-xl border border-line p-3"><p className="text-xs text-muted">Известная нагрузка, чел.-ч</p><strong>{hours(data.known_minutes)}</strong></div>
        <div className="rounded-xl border border-line p-3"><p className="text-xs text-muted">Пик дня</p><strong>{hours(data.current.peak_day_minutes)}</strong><span className="block text-xs text-muted">{data.current.peak_percent??'—'}% фонда</span></div>
        <div className="rounded-xl border border-line p-3"><p className="text-xs text-muted">Дефицит</p><strong>{hours(data.current.deficit_minutes)}</strong><span className="block text-xs text-muted">{data.current.overloaded_days} перегруж. смен</span></div>
        <div className="rounded-xl border border-line p-3"><p className="text-xs text-muted">Без норматива</p><strong>{data.unknown_operations}</strong><span className="block text-xs text-muted">работ с отметками</span></div>
      </div>
      {data.lower_bound_note&&<p className="text-sm text-muted" role="status">{data.lower_bound_note}</p>}
      {data.unknown_note&&<p className="text-sm text-amber-200" role="status">{data.unknown_note}</p>}
      {!!data.blocked_rows?.length&&<details className="rounded-xl border border-amber-400/30 p-3 text-sm">
        <summary className="cursor-pointer">Не включены из-за замечаний · {data.blocked_rows.length}</summary>
        <ul className="mt-2 space-y-1 text-xs">{data.blocked_rows.slice(0,60).map(row=><li key={row.row}>
          Строка {row.row} · {row.title||'Без названия'} {row.kind?`· ${row.kind}`:''} {row.reason?`· ${row.reason}`:''}
        </li>)}</ul>
      </details>}
      {data.current.deficit_minutes>0?<p className="text-sm text-rose-200" role="status">
        При {data.workers} сотрудниках и фонде {num(data.current.capacity_per_day)} мин/день дефицит {hours(data.current.deficit_minutes)} ({num(data.current.deficit_minutes)} мин).
      </p>:data.current.crew_deficit?<p className="text-sm text-rose-200" role="status">
        Фонда по минутам достаточно, но для одновременной работы бригады нужно ещё {data.current.crew_deficit} чел. (всего не менее {data.current.required_workers_lower_bound}).
      </p>:<p className="text-sm text-emerald-200" role="status">
        Известная часть графика помещается в доступный фонд при {data.workers} сотрудниках.
        {data.unknown_operations>0&&' Для части работ длительность не определена — итоговая потребность может быть выше.'}
      </p>}
      {!!data.unknown_rows.length&&<details className="rounded-xl border border-line p-3 text-sm">
        <summary className="cursor-pointer">Работы без длительности · {data.unknown_rows.length}</summary>
        <ul className="mt-2 space-y-1 text-xs">{data.unknown_rows.slice(0,60).map(row=><li key={row.row}>
          Строка {row.row} · {row.title||'без названия'} {row.kind?`· ${row.kind}`:''} {row.frequency?`· ${row.frequency}`:''}
        </li>)}</ul>
      </details>}
      <div className="overflow-x-auto">
        <table className="min-w-max border-collapse text-xs">
          <thead><tr>
            <th className="border-b border-line px-2 py-1 text-left">Сотрудников</th>
            <th className="border-b border-line px-2 py-1 text-left">Фонд/день</th>
            <th className="border-b border-line px-2 py-1 text-left">Пик</th>
            <th className="border-b border-line px-2 py-1 text-left">Дефицит</th>
            <th className="border-b border-line px-2 py-1 text-left">Перегрузок</th>
            <th className="border-b border-line px-2 py-1 text-left">Вывод</th>
          </tr></thead>
          <tbody>{data.scenarios.map(sc=><tr key={sc.workers} className={sc.workers===data.workers?'bg-accent/10':''}>
            <td className="border-b border-line/60 px-2 py-1">{sc.workers}</td>
            <td className="border-b border-line/60 px-2 py-1">{num(sc.capacity_per_day)} мин</td>
            <td className="border-b border-line/60 px-2 py-1">{num(sc.peak_percent??0)}%</td>
            <td className="border-b border-line/60 px-2 py-1">{num(sc.deficit_minutes)} мин</td>
            <td className="border-b border-line/60 px-2 py-1">{sc.overloaded_days}</td>
            <td className="border-b border-line/60 px-2 py-1">
              {sc.sufficient_known?'известная часть помещается':'дефицит'}{sc.workers!==data.workers&&
                <button type="button" className="ml-2 text-accent underline" onClick={()=>apply(sc.workers)}>сравнить</button>}
            </td>
          </tr>)}</tbody>
        </table>
      </div>
      <p className="text-xs text-muted">Доступно сотрудников в объекте: {data.available_workers}{data.roster_count?` (учебных: ${data.roster_count})`:''}. Расчёт рассчитан на любое число N; сравнение вариантов не записывает план и наряды.</p>
    </>}
  </section>;
}

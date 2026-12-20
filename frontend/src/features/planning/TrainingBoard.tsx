import {useRef,useState} from 'react';
import {Link,useSearchParams} from 'react-router-dom';
import {request} from '@/shared/api/request';
import {useApiQuery} from '@/shared/lib/useApiQuery';
import {useSession} from '@/shared/session/SessionContext';
import {Button,buttonClassName} from '@/shared/ui/Button';
import type {Calendar} from './SourceCalendar';
import {PlanLoadChart} from './PlanLoadChart';
import {PlanRecommendations} from './PlanRecommendations';
import type {ExcelAutoFixRequest} from './AnalysisExcelEditor';

type Job={id:string;day:number;start:string;end:string;offset:number;duration:number;worker:number;
  locked:boolean;order?:string;title:string;kind:string;minutes:number;row:number;window:number[];period:string;points?:number[]};
type Action='calculate'|'configure'|'move'|'rebalance_move'|'unlock'|'approve'|'release'|'revise'|'assign';
type Plan={revision:number;replaced:boolean;stopped:boolean;state:'empty'|'draft'|'approved'|'released';jobs:Job[];loads:number[];order_count:number;
  roster_key?:string;action?:Action;change?:{previous:string;current:string;row:number};history:{revision:number;action:Action}[]};
const labels={empty:'Исходный график',draft:'Черновик',approved:'Согласован',released:'Наряды созданы'};
const actions:Record<Action,string>={calculate:'Расчёт',configure:'Параметры сценария',move:'Перенос',rebalance_move:'Выравнивание',unlock:'Снято закрепление',approve:'Согласование',release:'Наряды созданы',revise:'Новый черновик',assign:'Выдано исполнителям'};
const num=(n:number)=>n.toLocaleString('ru-RU',{maximumFractionDigits:2});
const hrs=(m:number)=>{
  const total=Math.round(m);
  if(total<60)return `${num(m)} мин`;
  const h=Math.floor(total/60),rem=total%60;
  return rem?`${h} ч ${rem} мин`:`${h} ч`;
};
const short=(s:string)=>`${s.slice(8,10)}.${s.slice(5,7)} ${s.slice(11)}`;
const clock=(minute:number)=>`${String(Math.floor((minute+480)%1440/60)).padStart(2,'0')}:${String(minute%60).padStart(2,'0')}`;
const employee=(n:number)=>`Сотрудник ${n}`;
const field='min-w-0 rounded-lg border border-line bg-canvas-soft px-3 py-2 text-sm text-ink transition duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] hover:border-line-strong focus:border-accent';
const panel='min-w-0 rounded-2xl border border-line/70 bg-surface p-5';

type Comparison={capacity:number;baseline:number;baseline_peak:number;minutes:number;excluded:number;
  feasible:boolean;peak:number|null;reason?:string};

function ShiftComparison({path,revision,capacity,reserve}:{path:string;revision:number;capacity:number;reserve:number}){
  const [minutes,setMinutes]=useState(String(capacity));
  const [result,setResult]=useState<Comparison>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  async function compare(){
    if(busy)return;
    setBusy(true);setError('');setResult(undefined);
    try{
      const data=await request<{comparison:Comparison}>(`${path}?revision=${revision}&capacity_minutes=${Number(minutes)}`);
      setResult(data.comparison);
    }catch(e){setError(e instanceof Error?e.message:'Не удалось сравнить условия смен.');}
    finally{setBusy(false);}
  }
  return <details className={panel}>
    <summary className="cursor-pointer font-semibold">Хватит ли сотрудников?</summary>
    <p className="my-3 text-sm text-muted">Проверка фонда одной смены. Сохраняются окна, закрепления и резерв {hrs(reserve)}.
      Расчёт не определяет минимальный штат и не учитывает работы без подтверждённых данных.</p>
    <form className="flex flex-wrap items-end gap-3" onSubmit={e=>{e.preventDefault();void compare();}}>
      <label className="text-sm">Фонд ТО на смену, мин
        <input type="number" className={`${field} mt-1 block w-36`} min={1} max={Math.floor(1440-reserve)}
          required disabled={busy} value={minutes} onChange={e=>{setMinutes(e.target.value);setResult(undefined);setError('');}}/>
      </label>
      <Button type="submit" disabled={busy}>{busy?'Сравниваем…':'Сравнить без сохранения'}</Button>
    </form>
    {error&&<p role="alert">{error}</p>}
    {result&&<div role="status" className="mt-3 space-y-1 text-sm">
      <p>План: пик {hrs(result.baseline_peak)} при фонде {hrs(result.baseline)}.</p>
      <p>Сценарий: фонд {hrs(result.capacity)}. {result.feasible&&result.peak!==null
        ?`Все задания размещены. Пик ${hrs(result.peak)}.`:result.reason}</p>
      <p>Объём заданий: {hrs(result.minutes)}. Вне расчёта: {result.excluded}. Версия плана сохранена без изменений.</p>
    </div>}
  </details>;
}

export function TrainingBoard({source,path,works,onScenarioChanged}:{source:Calendar;path:string;works?:React.ReactNode;onScenarioChanged?:()=>void}){
  const {profile}=useSession();
  const [params,setParams]=useSearchParams();
  const rev=Number(params.get('trainingVersion'))||0;
  const [refresh,reload]=useState(0);
  const [selected,select]=useState(1);
  const query=useApiQuery(()=>request<Plan>(path+(rev?`?revision=${rev}`:'')),[path,rev,refresh]);
  const plan=query.data;
  if(!plan)return <div role="status">{query.error||'Открываем план…'}{query.error&&<Button onClick={()=>{
    const next=new URLSearchParams(params);next.delete('trainingVersion');setParams(next);reload(n=>n+1);
  }}>Последняя версия</Button>}</div>;
  return <>{!plan.revision?works:null}<Board key={`${path}:${rev}:${plan.revision}`} source={source} path={path} plan={plan} selected={selected} select={select} reload={()=>reload(n=>n+1)} onScenarioChanged={onScenarioChanged} trainingSite={!!profile?.trainingSite}/>
    {!!plan.revision&&<details><summary className="cursor-pointer">Состав работ · вне графика: {source.excluded.length}</summary>{works}</details>}</>;
}

function Board({source,path,plan,reload,selected,select,onScenarioChanged,trainingSite}:{source:Calendar;path:string;plan:Plan;reload:()=>void;selected:number;select:(n:number)=>void;onScenarioChanged?:()=>void;trainingSite:boolean}){
  const [params,setParams]=useSearchParams();
  const [editor,edit]=useState<{job:Job;day:number;time:string}|null>(null);
  const [confirm,ask]=useState<Action|null>(null);
  const [busy,setBusy]=useState(false);
  const [failure,fail]=useState('');
  const [scenarioYear,setScenarioYear]=useState(()=>String(source.scenario?.year??Number(source.month.slice(0,4))));
  const [shiftHours,setShiftHours]=useState(()=>source.scenario?.shift_hours??'22');
  const initialShare=Number(source.scenario?.to_share??2/3);
  const initialPct=String(Number((initialShare*100).toFixed(4)));
  const [toSharePct,setToSharePct]=useState(initialPct);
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
      if((action==='move'||action==='rebalance_move')&&typeof extra.day==='number')select(extra.day);
      else if(action==='move'&&editor)select(editor.day);
      if(action==='configure'&&onScenarioChanged)onScenarioChanged();
      version(result.revision);
      reload();
    }catch(e){fail(e instanceof Error?e.message:'Не удалось сохранить. Повторите действие.');}
    finally{setBusy(false);}
  }
  function openExcelRow(row:number,hint:string){
    const next=new URLSearchParams(params);
    next.set('tab','excel');
    next.set('excelRow',String(row));
    next.set('excelHint',hint);
    next.delete('excelFromDay');
    next.delete('excelToDay');
    setParams(next);
  }
  function openExcelAutoFix(req:ExcelAutoFixRequest){
    const next=new URLSearchParams(params);
    next.set('tab','excel');
    next.set('excelMode',req.mode);
    next.set('excelRow',String(req.row));
    next.set('excelTitle',req.title);
    if(req.fromPct)next.set('excelFromPct',String(req.fromPct));else next.delete('excelFromPct');
    if(req.afterPct)next.set('excelAfterPct',String(req.afterPct));else next.delete('excelAfterPct');
    if(req.mode==='move'){
      next.set('excelFromDay',String(req.fromDay));
      next.set('excelToDay',String(req.toDay));
      next.delete('excelPartRows');
      next.delete('excelTargetMin');
      next.delete('excelCurrentMin');
    } else {
      next.set('excelFromDay',String(req.day));
      next.delete('excelToDay');
      next.set('excelPartRows',req.partRows.join(','));
      next.set('excelTargetMin',String(req.targetMin));
      next.set('excelCurrentMin',String(req.currentMin));
    }
    next.delete('excelHint');
    setParams(next);
  }
  const latest=plan.history[0]?.revision??0;
  const historical=plan.revision!==latest;
  const readOnly=plan.replaced||plan.stopped||plan.action==='assign';
  const draft=plan.state==='draft'&&!historical&&!readOnly;
  const canConfigure=!!source.scenario?.unconfirmed&&!historical&&!readOnly&&(plan.state==='empty'||plan.state==='draft');
  const day=source.days[selected-1];
  const loads=plan.revision?plan.loads:source.days.map(d=>d.minutes);
  const jobs=plan.jobs.filter(j=>j.day===selected);
  const month=new Date(`${source.month}-01T12:00:00`);
  const nextStart=new Date(Date.UTC(month.getFullYear(),month.getMonth()+1,1)).toISOString().slice(0,10);
  const nextEnd=new Date(Date.UTC(month.getFullYear(),month.getMonth()+2,0)).toISOString().slice(0,10);
  const dateName=month.toLocaleDateString('ru-RU',{month:'long',year:'numeric'});
  const lead=(month.getDay()+6)%7;
  const tasks=new Map(source.tasks.map(t=>[t.row,t]));
  const total=loads.reduce((a,b)=>a+b,0);
  const overloadedDays=loads.map((load,idx)=>load>source.capacity?{shift:idx+1,deficit:Math.ceil(load-source.capacity)}:null).filter((x):x is {shift:number;deficit:number}=>x!==null);
  const totalDeficitMin=overloadedDays.reduce((acc,d)=>acc+d.deficit,0);
  const freeFundHours=Math.max(0,(source.days.length*source.capacity-total)/60);
  const next=plan.state==='empty'?'calculate':draft?'approve':plan.state==='approved'?'release':plan.roster_key?'assign':'revise';
  const button:Record<Action,string>={calculate:'Сформировать план ТО',configure:'Применить параметры',approve:'Согласовать план',release:'Сформировать наряды',revise:'Новый черновик',assign:'Выдать задания исполнителям',move:'',rebalance_move:'',unlock:''};
  const message:Record<Action,string>={calculate:'Работы будут распределены по сменам в пределах исходных окон и доступного фонда. Ручные закрепления сохранятся.',
    configure:'',
    approve:'Согласовать расчёт, разделение комплекса по точкам и границы дня и ночи? Для правок понадобится новый черновик.',
    release:`Сформировать ${plan.jobs.length} нарядов по плану? Им будут присвоены номера без отправки исполнителям.`,
    assign:`Выдать ${plan.jobs.length} заданий исполнителям объекта? Задания сразу появятся в разделе «Наряды» и в рабочем дне сотрудников.`,
    revise:'Сохранить новый черновик на основе этой версии? Предыдущая версия останется в истории.',
    move:'',rebalance_move:'',unlock:''};
  const error=failure&&<div role="alert" className="text-sm text-rose-300">{failure} <Button size="sm" variant="ghost"
    onClick={()=>{version(0);reload();}}>Обновить</Button></div>;
  return <section aria-label="План ТО" className="space-y-5">
    <header className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0 space-y-1.5">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="rounded-md bg-accent/12 px-2 py-0.5 font-medium text-accent">{trainingSite?'Учебный объект':'Предварительный план по Excel'}</span>
          {source.scenario?.unconfirmed&&<span className="rounded-md bg-amber-400/10 px-2 py-0.5 font-medium text-amber-200">Условия требуют подтверждения</span>}
          <span role="status" className="font-medium text-ink-soft">
            {plan.action==='assign'?'Задания выданы исполнителям':labels[plan.state]}{plan.revision>0&&` · v${plan.revision}`}
          </span>
        </div>
        <h3 className="break-words text-2xl font-semibold tracking-tight first-letter:uppercase">{dateName}</h3>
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
        {plan.action==='assign'&&<Link className={buttonClassName('primary')} to="/tasks">Назначенные работы →</Link>}
        {plan.revision>0&&nextEnd<='2200-12-31'&&<Link className={buttonClassName('secondary')}
          to={`/planning?mode=requirements&requirements_start=${nextStart}&requirements_end=${nextEnd}`}>
          Подготовить следующий месяц
        </Link>}
        {historical?<Button onClick={()=>version(0)}>К последней версии</Button>:!readOnly&&<>
          {draft&&<Button variant="secondary" disabled={busy||!!editor} onClick={()=>ask('calculate')}>Оптимизировать</Button>}
          {plan.state==='approved'&&<Button variant="secondary" disabled={busy} onClick={()=>ask('revise')}>Исправить</Button>}
          {(trainingSite||next==='calculate'||next==='revise')&&
            <Button disabled={busy||!!editor} onClick={()=>next==='calculate'?void save('calculate'):ask(next)}>
              {busy?'Сохраняем…':button[next]}</Button>}
        </>}
      </div>
    </header>
    {!trainingSite&&!readOnly&&<p className="text-sm text-muted">Расчёт использует условные смены. Для выпуска нарядов нужны подтверждённые смены и исполнители объекта.</p>}
    {plan.replaced&&<p role="status" className="text-sm text-muted">Книга заменена. Сохранённый план доступен только для чтения.</p>}
    {plan.stopped&&<p role="status" className="text-sm text-muted">Анализ остановлен. Сохранённый план доступен только для чтения.</p>}
    {confirm&&!historical&&!readOnly&&<div className={`${panel} space-y-3`} role="group" aria-label="Подтверждение">
      <p className="text-sm">{message[confirm]}</p>
      <div className="flex flex-wrap gap-2">
        <Button disabled={busy} onClick={()=>void save(confirm)}>Подтвердить</Button>
        <Button variant="ghost" disabled={busy} onClick={()=>ask(null)}>Отмена</Button>
      </div>
    </div>}
    {!editor&&error}
    {plan.change&&<p className="text-sm text-accent">Строка {plan.change.row}: {short(plan.change.previous)} → {short(plan.change.current)}</p>}

    <div className="overflow-hidden rounded-2xl border border-line/70 bg-surface">
      <div className="grid grid-cols-2 divide-y divide-line/60 md:grid-cols-4 md:divide-x md:divide-y-0">
        {[[plan.order_count?'Нарядов ТО':'Выполнений',plan.order_count||source.count],
          [plan.revision?'Занято по плану':'Время по книге',`${num(total/60)} ч`],
          ['Пик смены',`${hrs(Math.max(...loads))} / ${hrs(source.capacity)}`],
          ['Резерв смены',hrs(source.reserve)]].map(([title,value])=>
          <div key={title} className="px-5 py-4">
            <p className="text-xs font-medium text-muted">{title}</p>
            <p className="mt-1.5 text-xl font-semibold tracking-tight tabular-nums text-ink">{value}</p>
          </div>)}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-t border-line/60 bg-canvas-soft/60 px-5 py-3 text-xs">
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
          <span className={overloadedDays.length?'font-medium text-rose-200':'text-ink-soft'}>
            <span className={`mr-1.5 inline-block h-2 w-2 rounded-full ${overloadedDays.length?'bg-rose-400':'bg-accent'}`} aria-hidden="true"/>
            <strong className={overloadedDays.length?'font-semibold text-rose-200':'font-semibold text-ink'}>
              {overloadedDays.length?`Дефицит в ${overloadedDays.length} смен.`:'Размещённые работы укладываются в фонд смен'}
            </strong>
            <span className="ml-1.5 text-muted tabular-nums">
              {overloadedDays.length
                ?`нехватка ${hrs(totalDeficitMin)} (смены ${overloadedDays.slice(0,4).map(d=>d.shift).join(', ')})`
                :`По расчёту свободно ${num(freeFundHours)} ч`}
            </span>
          </span>
          <span className="text-muted">
            Вне расчёта: {source.excluded.length}. Численность персонала требует проверки.
          </span>
          <span className="text-muted">
            Потребность в материалах не рассчитана.{' '}
            <Link to="/procurement" className="ml-1 font-semibold text-accent hover:underline">Ведомость →</Link>
          </span>
        </div>
        {plan.revision>0&&total-source.minutes>0.005&&<p className="w-full text-muted">
          По книге: {num(source.minutes)} мин. Округление до целых минут вверх для каждого задания: +{num(total-source.minutes)} мин.
        </p>}
        {plan.jobs.length>source.count&&<p className="w-full text-muted">
          Выполнений по отметкам: {source.count}. После разделения комплексов по точкам: {plan.jobs.length} заданий.
        </p>}
        {source.scenario?.unconfirmed&&<details className="w-full sm:w-auto">
          <summary className="cursor-pointer font-semibold text-accent">
            Параметры сценария ({source.scenario.year} г., {num(Number(source.scenario.shift_hours))} ч)
          </summary>
          <div className="mt-3 space-y-3 rounded-xl border border-line/70 bg-surface p-4 text-sm">
            <p className="text-xs text-muted">В исходном Excel нет листа параметров смен — значения используются как сценарное допущение.</p>
            {canConfigure&&<div className="flex flex-wrap items-end gap-3">
              <label className="text-xs text-ink-soft">Год расчёта
                <input className={`${field} mt-1 block w-28`} type="number" min={2024} max={2100} disabled={busy}
                  value={scenarioYear} onChange={e=>setScenarioYear(e.target.value)}/></label>
              <label className="text-xs text-ink-soft">Фонд смены, ч
                <input className={`${field} mt-1 block w-28`} type="number" min={1} max={24} step={0.5} disabled={busy}
                  value={shiftHours} onChange={e=>setShiftHours(e.target.value)}/></label>
              <label className="text-xs text-ink-soft">Доля ТО, %
                <input className={`${field} mt-1 block w-28`} type="number" min={0.0001} max={100} step="any" disabled={busy}
                  value={toSharePct} onChange={e=>setToSharePct(e.target.value)}/></label>
              <Button size="sm" variant="secondary" disabled={busy} onClick={()=>void save('configure',{
                scenario_year:Number(scenarioYear),
                shift_hours:Number(shiftHours),
                to_share:toSharePct===initialPct?initialShare:Number(toSharePct)/100,
              })}>Применить и пересчитать</Button>
            </div>}
          </div>
        </details>}
      </div>
    </div>
    {!historical&&!plan.replaced&&!plan.stopped&&plan.revision>0&&
      <ShiftComparison path={path} revision={plan.revision} capacity={source.capacity} reserve={source.reserve}/>}
    {!plan.revision&&<p className="text-xs text-muted">Проверьте работы, окна и условия смен. Нажмите «Сформировать план ТО», чтобы распределить задания внутри допустимых окон без превышения фонда.</p>}
    {!historical&&!plan.replaced&&!plan.stopped&&(
      <PlanRecommendations
        source={source}
        loads={loads}
        jobs={plan.jobs}
        revision={plan.revision}
        draft={draft}
        canRevise={!readOnly&&(plan.state==='approved'||plan.state==='released')}
        canConfigure={canConfigure}
        assigned={plan.action==='assign'}
        busy={busy}
        onSelectDay={select}
        onApplyMove={(jobId,targetDay,time)=>void save('rebalance_move',{job_id:jobId,day:targetDay,time})}
        onOpenExcelRow={openExcelRow}
        onOpenExcelAutoFix={openExcelAutoFix}
        onStartRevise={()=>ask('revise')}
        onApplyConfigure={({shift_hours,to_share})=>void save('configure',{
          scenario_year:Number(scenarioYear),
          shift_hours,
          to_share,
        })}
      />
    )}
    <div className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(22rem,0.88fr)_minmax(0,1.12fr)]">
      <div className={`${panel} space-y-4`}>
        <h4 className="text-base font-semibold">Нагрузка по сменам</h4>
        <div className="grid grid-cols-7 gap-1.5 text-center text-xs">
          {['Пн','Вт','Ср','Чт','Пт','Сб','Вс'].map(s=><span className="pb-1 font-medium text-muted" key={s}>{s}</span>)}
          {source.days.map((d,i)=><button key={d.date} type="button" disabled={busy||!!editor} onClick={()=>select(i+1)}
            aria-label={`Смена ${i+1}, ${employee(d.worker)}, ${hrs(loads[i])}`} aria-pressed={i+1===selected}
            style={i===0?{gridColumnStart:lead+1}:undefined}
            className="min-h-12 min-w-0 rounded-lg border border-transparent bg-canvas-soft px-1 py-2 text-sm font-medium tabular-nums transition duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] hover:border-line-strong hover:bg-surface-raised aria-pressed:border-accent aria-pressed:bg-accent/12 aria-pressed:text-accent">
            {i+1}<span className="mt-1.5 block h-1 overflow-hidden rounded-full bg-white/10">
              <span className={`block h-full rounded-full ${loads[i]>source.capacity?'bg-rose-400':loads[i]>source.capacity*.9?'bg-amber-400':'bg-accent'}`}
                style={{width:`${Math.min(100,loads[i]*100/source.capacity)}%`}}/></span>
          </button>)}
        </div>
        <div className="border-t border-line/60 pt-3">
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
          <span className="text-sm tabular-nums text-accent">{hrs(loads[selected-1])} из {hrs(source.capacity)}</span>
        </div>
        {!plan.revision&&day.jobs.map((j,i)=><div className="border-b border-line py-3 last:border-0" key={i}>
          <p className="text-xs font-semibold text-accent">{j.period} · {hrs(j.minutes)} · {tasks.get(j.row)?.kind}</p>
          <p className="mt-1 break-words text-sm">{tasks.get(j.row)?.title}</p>
          {j.points&&<p className="text-xs text-muted">Точки {j.points.join(', ')}</p>}</div>)}
        {jobs.map(j=><details key={`${plan.revision}:${j.id}`} className="border-b border-line py-3 last:border-0">
          <summary className="cursor-pointer break-words">
            <span className="font-semibold tabular-nums text-accent">{j.start.slice(11)}–{j.end.slice(11)}</span>
            <span className="text-xs text-muted tabular-nums"> {j.end.slice(0,10)!==day.date?'(+1) ':''}· {j.kind} · {hrs(j.duration)} {j.locked?' · закреплено':''}</span>
            <span className="mt-1 block text-sm">{j.title}</span>
            {j.order&&<span className="text-xs text-accent">Наряд {j.order}</span>}
          </summary>
          <div className="mt-2 space-y-2 text-sm">
            <p className="text-muted">{j.period} · числа {j.window.join('–')} · норма {hrs(j.minutes)} · строка {j.row}</p>
            {j.order&&<p>Наряд {j.order} · {employee(j.worker)} · {short(j.start)} — {short(j.end)}</p>}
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
    {!!plan.revision&&(
      <PlanLoadChart
        days={source.days}
        loads={loads}
        jobs={plan.jobs}
        capacity={source.capacity}
        selectedDay={selected}
        onSelectDay={select}
      />
    )}
    <details className={panel}>
      <summary className="cursor-pointer font-semibold">Основание расчёта и замечания</summary>
      <div className="mt-3 space-y-2 break-words text-sm">
        <p>{[source.source,source.parameters,source.roster].filter(Boolean).join(' · ')}</p><p className="break-all text-xs text-muted">SHA-256: {source.sha256}</p>
        {source.review.map(r=><p key={r}>{r}</p>)}
        {source.split.length>0&&<p>Работы разделены по точкам внутри окна: строки {source.split.join(', ')}.</p>}
      </div>
    </details>
  </section>;
}

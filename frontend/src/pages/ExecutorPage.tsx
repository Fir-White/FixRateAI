import { readQueries } from "@/shared/api/readQueries";
import { useDeferredValue, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { maintenanceApi } from "@/shared/api/maintenance";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { useSession } from "@/shared/session/SessionContext";
import { formatDate, todayAt } from "@/shared/lib/format";
import { DEMO_DATE, isTaskOverdue, taskWorkDate } from "@/shared/lib/operations";
import { useSiteDateTime } from "@/shared/lib/useSiteDateTime";
import { PageHeader } from "@/shared/ui/PageHeader";
import { EmptyState, ErrorState, LoadingState } from "@/shared/ui/States";
import { Button, buttonClassName } from "@/shared/ui/Button";
import { Icon } from "@/shared/ui/Icon";
import { OverdueBadge, TaskStateBadge } from "@/shared/ui/StatusBadge";
import type { MaintenanceTask, TaskState } from "@/shared/types/domain";
import { Input, Select } from "@/shared/ui/Form";
import "./executor-redesign.css";
import { WorkdayHeading, WorkdayUpcoming, type WorkdaySignal } from '@/features/navigation/Workday';
import { WorkdayAssistant } from '@/features/assistant/WorkdayAssistant';
import { DEMO_MODE } from '@/shared/api/request';
import { hasWorkspaceReports, workspaceReportCall, workspaceReportTask, type WorkspaceReportEntry } from "@/shared/lib/workspaceReport";
import { useMediaQuery } from "@/shared/lib/useMediaQuery";
import { FIELD_MEDIA } from "@/features/executor/fieldViewport";
import { FieldDay, FieldHeading, FieldLoadError, FieldTaskCard } from "@/features/executor/FieldWork";
import type { ApiQuery } from "@/shared/lib/useApiQuery";
const ACTIVE:TaskState[]=["assigned","in_progress","rework_required"];
const ORDER:Record<TaskState,number>={in_progress:0,rework_required:1,assigned:2,submitted:3,accepted:4,draft:5,cancelled:6};
export function ExecutorPage(){
 const {profile}=useSession(); const id=profile?.userId??"";
  const path=useLocation().pathname.replace(/\/+$/, "");
  const reportsView=path==="/executor/reports";
  const field = useMediaQuery(FIELD_MEDIA);
  const [retry,setRetry] = useState(0);
 const query=useApiQuery(async()=>{
   try { return await maintenanceApi.listExecutorTasks(id); }
   catch(error) {
     if (!(error instanceof TypeError) || !hasWorkspaceReports()) throw error;
     return (await workspaceReportCall<WorkspaceReportEntry["task"][]>("list")).map(task=>workspaceReportTask(task,id));
   }
  },[id,retry],undefined,readQueries.tasks.key);
 const [params,setParams]=useSearchParams(); const equipment=params.get("equipment");
 const filter=fieldQueues.find(([value])=>value===params.get('queue'))?.[0]??'active';
 const setFilter=(value:ExecutorQueue)=>setParams(previous=>{const next=new URLSearchParams(previous);next.set("queue",value);next.delete('page');return next;});
 const [search,setSearch]=useState(""); const [from,setFrom]=useState(""); const [to,setTo]=useState(""); const [sort,setSort]=useState("priority");
 const workday=path==="/executor"&&!equipment&&!params.has('queue')&&!params.has('page');
 const timezone=profile?.timezone??"Asia/Yekaterinburg";
 const today=DEMO_MODE?DEMO_DATE:todayAt(timezone);
 const all=[...(query.data??[])].filter(t=>!equipment||t.equipmentId===equipment).sort((a,b)=>Number(isTaskOverdue(b))-Number(isTaskOverdue(a))||ORDER[a.state]-ORDER[b.state]);
 const history=all.filter(t=>`${t.title} ${t.equipmentName} ${t.code}`.toLocaleLowerCase("ru").includes(search.toLocaleLowerCase("ru"))&&(!from||!!t.mandatoryDueDate&&t.mandatoryDueDate>=from)&&(!to||!!t.mandatoryDueDate&&t.mandatoryDueDate<=to));
 if(sort!=="priority")history.sort((a,b)=>!a.mandatoryDueDate?1:!b.mandatoryDueDate?-1:(sort==="newest"?-1:1)*a.mandatoryDueDate.localeCompare(b.mandatoryDueDate));
 const items=reportsView?all.filter(task=>task.activeExecutionId):filter==="all"?history:all.filter(task=>matchesExecutorQueue(task,filter,today,timezone));
 const spotlight=!reportsView&&filter==="active"?items.find(t=>t.state==="in_progress")??items[0]:undefined;
 const rows=items.filter(task=>task.id!==spotlight?.id),pageSize=spotlight?24:25,pages=Math.max(1,Math.ceil(rows.length/pageSize)),requested=Number(params.get('page')??1),page=Number.isSafeInteger(requested)?Math.max(1,Math.min(pages,requested)):1;
 const setPage=(value:number)=>setParams(previous=>{const next=new URLSearchParams(previous);next.set('page',String(value));return next;});
  const retryLoad = () => setRetry(value => value + 1);
  const workdayQuery = workday&&query.status==="success"
    ? {...query,data:query.data.filter(task=>task.assignees.some(assignee=>assignee.executorId===id))} : query;
  const signals: WorkdaySignal[] = workday&&workdayQuery.status==="success" ? [
    {value:workdayQuery.data.filter(task=>matchesExecutorQueue(task,"today",today,timezone)).length,label:"Сегодня",to:"/executor/tasks?queue=today"},
    {value:workdayQuery.data.filter(task=>matchesExecutorQueue(task,"overdue",today,timezone)).length,label:"Просрочено",to:"/executor/tasks?queue=overdue",tone:"danger"},
    {value:workdayQuery.data.filter(task=>task.state==="rework_required").length,label:"На доработке",to:"/executor/tasks?queue=rework_required",tone:"warning"},
  ] : [];
  const submitted=workday&&workdayQuery.data?.filter(task=>task.state==="submitted").length;
  if (submitted) signals.push({value:submitted,label:"На проверке",to:"/executor/tasks?queue=submitted"});
  if (field) return workday
    ? <FieldDay query={workdayQuery} today={today} timezone={timezone} site={profile?.siteName} retry={retryLoad} signals={signals}/>
    : <FieldQueue query={query} today={today} timezone={timezone} reports={reportsView} retry={retryLoad} />;
 if (workday) {
   const assigned = (workdayQuery.data??[]).filter(task=>ACTIVE.includes(task.state));
   const upcoming = assigned.map(task=>({task,day:taskWorkDate(task,timezone)??""})).filter(item=>item.day>=today)
     .sort((a,b)=>a.day.localeCompare(b.day)||(a.task.scheduledStart??"z").localeCompare(b.task.scheduledStart??"z"));
   const upcomingTasks = upcoming.length ? upcoming.map(item=>item.task) : assigned;
   return <div className="space-y-6 executor-workspace">
     <WorkdayHeading title="С чего начнём рабочий день?" description={`Ваши задания · ${profile?.siteName??""}`} label="Задания на день" signals={signals}/>
     <WorkdayAssistant/>
     {query.status==="loading"&&<LoadingState label="Загрузка назначенных заданий"/>}
     {query.status==="error"&&<ErrorState description={query.error}/>}
     {query.status==="success"&&<WorkdayUpcoming tasks={upcomingTasks} link="/calendar" linkText="Мой календарь"/>}
   </div>;
 }
 const tabKeys: readonly ExecutorQueue[]=["active","submitted","all"];
 const tabs=fieldQueues.filter(([value])=>tabKeys.includes(value)||value===filter);
 return <div className={`space-y-6 executor-workspace${spotlight?" has-spotlight":""}`}>
 {reportsView
   ? <PageHeader title="Мои отчёты" description="Сохранённые отчёты по вашим заданиям и состояние приёмки."/>
   : <PageHeader title="Мои задания" description="Назначенные вам работы и обязательные сроки."/>}
 {query.status==="loading"&&<LoadingState label="Загрузка назначенных заданий"/>}{query.status==="error"&&<ErrorState description={query.error}/>}
 {query.status==="success"&&<>{!reportsView&&<div className="executor-tabs">{tabs.map(([value,label])=><button key={value} aria-pressed={filter===value} onClick={()=>setFilter(value)}>{label}<strong>{value==="all"?all.length:all.filter(task=>matchesExecutorQueue(task,value,today,timezone)).length}</strong></button>)}</div>}
 {!reportsView&&filter==="all"&&<section aria-label="Поиск по загруженным заданиям" className="fr-history-toolbar"><label className="fr-history-search">Поиск<Input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Работа, оборудование или код"/></label><label>Срок с<Input type="date" value={from} onChange={e=>setFrom(e.target.value)}/></label><label>Срок по<Input type="date" value={to} onChange={e=>setTo(e.target.value)}/></label><label className="fr-history-order">Порядок<Select value={sort} onChange={e=>setSort(e.target.value)}><option value="priority">По приоритету</option><option value="newest">Поздние сроки</option><option value="oldest">Ранние сроки</option></Select></label><p>Найдено {items.length} из {all.length} загруженных заданий</p>{(search||from||to)&&<button onClick={()=>{setSearch("");setFrom("");setTo("");}}>Сбросить поиск и период</button>}</section>}
 {equipment&&<div className="ops-active-filters"><span>Показаны задания выбранного оборудования</span><button onClick={()=>setParams({})}>Сбросить ×</button></div>}
 {spotlight&&<section className="executor-spotlight"><div className="flex flex-wrap gap-2"><span className="text-xs text-muted font-mono">{spotlight.code}</span><TaskStateBadge state={spotlight.state}/>{isTaskOverdue(spotlight)&&<OverdueBadge/>}</div><h2>{spotlight.title}</h2><p>{spotlight.equipmentName}</p><div className="executor-spotlight-bottom"><div><span>Обязательный срок</span><strong>{formatDate(spotlight.mandatoryDueDate)}</strong></div><Link to={`/executor/tasks/${spotlight.id}`} className={buttonClassName("primary")}>{spotlight.state==="in_progress"?"Продолжить работу":"Открыть задание"}<Icon name="chevron" size={17}/></Link></div></section>}
 {items.length===0?(reportsView
   ? <EmptyState title="Сохранённых отчётов пока нет" description="Черновик появится здесь, когда вы начнёте работу." action={<Link to="/executor/tasks" className={buttonClassName("secondary")}>Открыть задания</Link>}/>
   : <EmptyState title={filter==="all"&&(search||from||to)?"По этим условиям задания не найдены":all.length?"В этой очереди пока нет заданий":"Назначенных заданий нет"} description={filter==="all"&&(search||from||to)?"Измените поиск или сбросьте период.":"Когда диспетчер назначит работу, она появится здесь."}/>):<div className="executor-queue">{rows.slice((page-1)*pageSize,page*pageSize).map(task=><TaskRow key={task.id} task={task}/>)}</div>}
 {pages>1&&<nav className="fr-pagination" aria-label="Страницы моих заданий"><Button variant="secondary" disabled={page===1} onClick={()=>setPage(page-1)}>Предыдущая</Button><span>{page} / {pages}</span><Button variant="secondary" disabled={page===pages} onClick={()=>setPage(page+1)}>Следующая</Button></nav>}
 <div className="executor-handoff"><Icon name="quality" size={19}/><p>После сдачи отчёт фиксируется и передаётся инженеру. При возврате на доработку сохраняются предыдущие попытки.</p></div></>}
 </div>;
}
function TaskRow({task}:{task:MaintenanceTask}){const dateTime=useSiteDateTime();return <article className="executor-task-row"><div className="executor-row-top"><span>{task.code}</span><TaskStateBadge state={task.state}/>{isTaskOverdue(task)&&<OverdueBadge/>}</div><Link to={`/executor/tasks/${task.id}`}><h2>{task.title}</h2><Icon name="chevron" size={20}/></Link><p>{task.equipmentName}</p><div className="executor-row-dates"><span>Срок <b>{formatDate(task.mandatoryDueDate)}</b></span><span>План <b>{dateTime(task.scheduledStart)}</b></span></div></article>;}

const fieldQueues = [
  ["active","К выполнению"], ["today","Сегодня"], ["upcoming","Предстоящие"], ["in_progress","В работе"],
  ["overdue","Просроченные"], ["rework_required","На доработке"], ["submitted","На проверке"], ["accepted","Завершённые"], ["all","Все"],
] as const;
type ExecutorQueue = typeof fieldQueues[number][0];

function matchesExecutorQueue(task: MaintenanceTask, queue: ExecutorQueue, today: string, timezone: string) {
  switch (queue) {
    case "all": return true;
    case "active": return ACTIVE.includes(task.state);
    case "overdue": return ACTIVE.includes(task.state)&&isTaskOverdue(task);
    case "today":
    case "upcoming": {
      const date=taskWorkDate(task,timezone);
      return ACTIVE.includes(task.state)&&!!date&&(queue==="today"?date===today:date>today);
    }
    default: return task.state===queue;
  }
}

function FieldQueue({ query, today, timezone, reports, retry }: {
  query: ApiQuery<MaintenanceTask[]>; today: string; timezone: string; reports: boolean; retry: () => void;
}) {
  const [params,setParams] = useSearchParams();
  const search = params.get("q") ?? "";
  const equipment = params.get("equipment");
  const from = params.get("from") ?? "", to = params.get("to") ?? "", sort = params.get("sort") ?? "priority";
  const needle = useDeferredValue(search).trim().toLocaleLowerCase("ru");
  const queue = fieldQueues.find(([value]) => value === params.get("queue"))?.[0] ?? "active";
  const change = (key:string,value:string,replace=false) => setParams(previous => {
    const next = new URLSearchParams(previous);
    if (value) next.set(key,value); else next.delete(key);
    if (key !== "page") next.delete("page");
    return next;
  }, { replace });
  const items = (query.data ?? []).filter(task => {
    if (equipment && task.equipmentId !== equipment) return false;
    if (reports && !task.activeExecutionId) return false;
    if (needle && !`${task.title} ${task.equipmentName} ${task.code}`.toLocaleLowerCase("ru").includes(needle)) return false;
    if ((from && (!task.mandatoryDueDate || task.mandatoryDueDate < from)) ||
        (to && (!task.mandatoryDueDate || task.mandatoryDueDate > to))) return false;
    return reports||matchesExecutorQueue(task,queue,today,timezone);
  }).sort((a,b) => {
    if (sort !== "priority") {
      if (!a.mandatoryDueDate || !b.mandatoryDueDate) return Number(!a.mandatoryDueDate)-Number(!b.mandatoryDueDate);
      return (sort === "newest" ? -1 : 1)*a.mandatoryDueDate.localeCompare(b.mandatoryDueDate);
    }
    return Number(isTaskOverdue(b))-Number(isTaskOverdue(a)) || ORDER[a.state]-ORDER[b.state] ||
      (a.scheduledStart ?? "z").localeCompare(b.scheduledStart ?? "z");
  });
  const pages = Math.max(1,Math.ceil(items.length/25)), requested = Number(params.get("page") ?? 1);
  const page = Number.isSafeInteger(requested) ? Math.max(1,Math.min(pages,requested)) : 1;
  return <div className="field-page">
    <FieldHeading eyebrow={reports?"Отчёты по нарядам":"Работы на объекте"} title={reports?"Мои отчёты":"Мои задания"}
      caption={reports?"Черновики, отправленные отчёты и решения инженера":undefined} />
    {query.status === "loading" && <LoadingState label="Загружаем задания…" />}
    {query.status === "error" && <FieldLoadError retry={retry} />}
    {query.status === "success" && <>
      {!reports && <div className="field-filters">
        <label className="field-search"><Icon name="search" size={19} /><Input type="search" aria-label="Поиск заданий"
          name="q" value={search} onChange={event => change("q",event.target.value,true)} placeholder="Работа или оборудование…" maxLength={160} /></label>
        <label className="field-select"><span>Показать</span><Select aria-label="Очередь заданий" name="queue" value={queue} onChange={event => change("queue",event.target.value)}>
          {fieldQueues.map(([value,label]) => <option key={value} value={value}>{label}</option>)}
        </Select></label>
        <details className="field-more-filters"><summary>Срок и сортировка</summary><div>
          <label>Срок с<Input name="from" type="date" value={from} max={to || undefined} onChange={event=>change("from",event.target.value)} /></label>
          <label>Срок по<Input name="to" type="date" value={to} min={from || undefined} onChange={event=>change("to",event.target.value)} /></label>
          <label>Порядок<Select name="sort" value={sort} onChange={event=>change("sort",event.target.value)}>
            <option value="priority">По приоритету</option><option value="newest">Поздние сроки</option><option value="oldest">Ранние сроки</option>
          </Select></label>
        </div></details>
      </div>}
      {equipment && <Button variant="secondary" onClick={()=>change("equipment","")}>Показать всё оборудование</Button>}
      {!items.length ? <EmptyState title={reports?"Сохранённых отчётов пока нет":needle?"Подходящих заданий нет":"В этой очереди пока нет заданий"}
        description={reports?"Черновик появится здесь, когда вы начнёте работу.":"Попробуйте изменить поиск или выбрать другую очередь."}
        action={reports?<Link to="/executor/tasks" className={buttonClassName("secondary")}>Открыть задания</Link>:undefined} />
        : <div className="field-section" aria-label={reports?"Сохранённые отчёты":"Список заданий"}>
          {items.slice((page-1)*25,page*25).map(task=><FieldTaskCard key={task.id} task={task} />)}
        </div>}
      {pages>1 && <nav className="field-pagination" aria-label="Страницы моих заданий">
        <Button variant="secondary" aria-label="Предыдущая страница" disabled={page===1} onClick={()=>change("page",String(page-1))}><Icon name="back" size={18} /></Button>
        <span>{page} из {pages}</span>
        <Button variant="secondary" aria-label="Следующая страница" disabled={page===pages} onClick={()=>change("page",String(page+1))}><Icon name="chevron" size={18} /></Button>
      </nav>}
    </>}
  </div>;
}

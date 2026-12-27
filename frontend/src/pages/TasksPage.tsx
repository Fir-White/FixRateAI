import { readQueries } from "@/shared/api/readQueries";
import { maintenanceApi } from "@/shared/api/maintenance";
import { DEMO_MODE, request } from "@/shared/api/request";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { useWorkspaceState } from "@/shared/lib/workspaceState";
import { PageHeader } from "@/shared/ui/PageHeader";
import { Card } from "@/shared/ui/Card";
import { Callout } from "@/shared/ui/Callout";
import { EmptyState, ErrorState, LoadingState } from "@/shared/ui/States";
import { Button, buttonClassName } from "@/shared/ui/Button";
import { FilterChip } from "@/shared/ui/FilterChip";
import { Input, Select } from "@/shared/ui/Form";
import { Icon } from "@/shared/ui/Icon";
import { TaskTable } from "@/entities/task/TaskTable";
import { CreateDirectOrderModal } from "@/features/assignment/DirectOrderControls";
import { useSession } from "@/shared/session/SessionContext";
import { canOpenSection, canOperate, hasPermission } from "@/shared/lib/roles";
import { isTaskFilter, matchesTaskFilter, TASK_FILTERS, taskWorkDate, taskPriority, type TaskFilter } from "@/shared/lib/operations";
import { formatShortDate } from "@/shared/lib/format";
import "./management-redesign.css";

export function TasksPage() {
  const {profile}=useSession();
  const [reloadNonce,setReloadNonce]=useState(0);
  const [createOpen,setCreateOpen]=useState(false);
  const [createdOrder,setCreatedOrder]=useState<{id:string;code:string;title:string}|null>(null);
  const [timePreset,setTimePreset]=useState<"all"|"today"|"week"|"overdue">("all");
  const [reassignOpen,setReassignOpen]=useState(false);
  const [fromExec,setFromExec]=useState("");
  const [toExec,setToExec]=useState("");
  const [reassignProgress,setReassignProgress]=useState("");
  const [reassignNotice,setReassignNotice]=useState("");
  const [reassignError,setReassignError]=useState("");
  const query=useApiQuery(readQueries.tasks.load,[reloadNonce],undefined,readQueries.tasks.key);
  const [params,setParams]=useSearchParams();
  const [savedFilter,setSavedFilter]=useWorkspaceState<TaskFilter>("tasks.filter","all",isTaskFilter);
  const status=params.get("status"); const filter=isTaskFilter(status)?status:savedFilter;
  const search=params.get("q")??"", equipment=params.get("equipment")??"", assignee=params.get("assignee")??"", date=params.get("date"), due=params.get("due");
  const timezone=profile?.timezone??"Asia/Yekaterinburg";
  const update=(key:string,value:string,replace=false)=>{const next=new URLSearchParams(params);if(key!=="page")next.delete("page");if(value)next.set(key,value);else next.delete(key);setParams(next,{replace});};
  const changeFilter=(value:TaskFilter)=>{setSavedFilter(value);update("status",value);};
  const clear=()=>{setSavedFilter("all");setTimePreset("all");setParams({});};
  const all=query.status==="success"?query.data:[];
  const todayIso=useMemo(()=>new Intl.DateTimeFormat("en-CA",{timeZone:timezone}).format(new Date()),[timezone]);
  const weekEndIso=useMemo(()=>{
    const d=new Date();
    d.setDate(d.getDate()+7);
    return new Intl.DateTimeFormat("en-CA",{timeZone:timezone}).format(d);
  },[timezone]);
  const options=[...new Map(all.filter(t=>t.equipmentId).map(t=>[t.equipmentId!,t.equipmentName])).entries()];
  const assigneeOptions=useMemo(()=>{
    const map=new Map<string,{name:string;count:number}>();
    for(const t of all){
      if(t.state==="cancelled")continue;
      for(const person of t.assignees){
        const prev=map.get(person.executorId);
        if(prev)prev.count+=1;else map.set(person.executorId,{name:person.name,count:1});
      }
    }
    return [...map.entries()].sort((a,b)=>a[1].name.localeCompare(b[1].name,"ru"));
  },[all]);
  const tasks=useMemo(()=>all.filter(task=>{
    if(!matchesTaskFilter(task,filter))return false;
    if(equipment&&task.equipmentId!==equipment)return false;
    if(assignee&&!task.assignees.some(a=>a.executorId===assignee))return false;
    const workDay=taskWorkDate(task,timezone);
    if(date&&workDay!==date)return false;
    if(due&&task.mandatoryDueDate!==due)return false;
    if(timePreset==="today"&&workDay!==todayIso)return false;
    if(timePreset==="week"&&(!workDay||workDay<todayIso||workDay>weekEndIso))return false;
    if(timePreset==="overdue"&&!task.isOverdue)return false;
    if(search.trim()&&![task.code,task.title,task.equipmentName,...task.assignees.map(a=>a.name)].join(" ").toLocaleLowerCase("ru").includes(search.trim().toLocaleLowerCase("ru")))return false;
    return true;
  }),[query.data,filter,equipment,assignee,date,due,timePreset,todayIso,weekEndIso,search,timezone]);
  const reassignableTasks=useMemo(()=>
    fromExec ? tasks.filter(t=>t.state==="assigned"&&t.assignees.some(a=>a.executorId===fromExec)) : [],
  [tasks,fromExec]);
  async function runBulkReassign(){
    if(!fromExec||!toExec||fromExec===toExec||!reassignableTasks.length||reassignProgress)return;
    setReassignError("");setReassignNotice("");
    let done=0;
    try{
      for(let i=0;i<reassignableTasks.length;i++){
        const t=reassignableTasks[i];
        setReassignProgress(`Переназначаем ${i+1} из ${reassignableTasks.length}…`);
        const startLocal=(t.scheduledStart||`${t.mandatoryDueDate||todayIso}T08:00`).slice(0,16);
        const durMin=Math.max(15,Math.round(Number(t.normHours||1)*60));
        await maintenanceApi.directAssignTask(t.id,{
          expected_revision:t.revision,
          executor_id:toExec,
          planned_start_local:startLocal,
          duration_minutes:durMin,
          due_date:t.mandatoryDueDate||null,
          reason:"Замена исполнителя",
        });
        done+=1;
      }
      const targetName=assigneeOptions.find(([id])=>id===toExec)?.[1].name??"нового исполнителя";
      setReassignNotice(`Переназначено нарядов: ${done} → ${targetName}.`);
      setReassignOpen(false);
      setReloadNonce(n=>n+1);
    }catch(e){
      setReassignError(e instanceof Error?e.message:"Не удалось переназначить часть нарядов.");
      if(done>0)setReloadNonce(n=>n+1);
    }finally{
      setReassignProgress("");
    }
  }
  const mayCheckPlans=!DEMO_MODE&&(profile?.role==="chief_engineer"||profile?.role==="engineer")&&hasPermission(profile,"edit_plan")&&hasPermission(profile,"edit_source_workbook");
  const pendingPlans=useApiQuery(()=>mayCheckPlans?request<{items:{analysis_id:string;revision:number;month:string;order_count:number;job_count:number;assigned:boolean}[]}>("/api/v1/maintenance/document-analyses?training=true"):Promise.resolve({items:[]}),[mayCheckPlans]);
  const unissuedPlan=pendingPlans.data?.items.find(p=>!p.assigned);
  const primaryFilters=TASK_FILTERS.filter(item=>["all","assigned","in_progress","submitted","accepted","unassigned","attention","cancelled"].includes(item.value));
  const ordered=[...tasks].sort((a,b)=>taskPriority(a)-taskPriority(b)||(a.mandatoryDueDate??a.scheduledStart??"z").localeCompare(b.mandatoryDueDate??b.scheduledStart??"z")||a.id.localeCompare(b.id));
  const pageCount=Math.max(1,Math.ceil(ordered.length/25));
  const requestedPage=Number(params.get("page")??1);
  const page=Number.isSafeInteger(requestedPage)?Math.min(pageCount,Math.max(1,requestedPage)):1;
  const visible=ordered.slice((page-1)*25,page*25);
  return <div className="space-y-6 fr-task-page">
    <PageHeader title="Наряды и назначения" description={profile?.role==="director"?"Обязательные сроки, выполнение работ и решения инженера.":"Назначайте бригады, контролируйте оборудование и сроки."}
      actions={<>
        {!DEMO_MODE&&canOperate(profile?.role)&&<Button onClick={()=>setCreateOpen(true)}><Icon name="plus" size={16}/>Создать наряд</Button>}
        {!DEMO_MODE&&canOperate(profile?.role)&&assigneeOptions.length>=2&&<Button variant="secondary" onClick={()=>{
          setReassignOpen(v=>!v);setReassignError("");setReassignNotice("");
          if(!fromExec&&assigneeOptions[0])setFromExec(assignee||assigneeOptions[0][0]);
          if(!toExec&&assigneeOptions[1])setToExec(assigneeOptions[1][0]);
        }}>Заменить исполнителя</Button>}
        {!DEMO_MODE&&profile&&profile.role!=="executor"&&(
          <a
            href="/api/v1/maintenance/work-orders/export-all.xlsx"
            className={buttonClassName("secondary")}
            title="Скачать сводный Excel по всем актуальным нарядам объекта за все месяцы"
          >
            Скачать все наряды
          </a>
        )}
        <Link to="/calendar" className={buttonClassName("secondary")}><Icon name="calendar" size={16}/>Календарь</Link>{hasPermission(profile,"order_table")&&
        <Link to="/planning?mode=orders" className={buttonClassName("secondary")}>Редактировать наряды</Link>}
        {canOpenSection(profile?.role,"quality")&&<Link to="/quality" className={buttonClassName("secondary")}>Открыть приёмку</Link>}</>}/>
    {createdOrder&&<Callout tone="success">Создан наряд <strong>{createdOrder.code}</strong> («{createdOrder.title}»).{' '}
      <Link className="font-semibold underline" to={`/tasks/${createdOrder.id}`}>Открыть карточку наряда →</Link></Callout>}
    {reassignNotice&&<Callout tone="success">{reassignNotice}</Callout>}
    {reassignError&&<Callout tone="danger">{reassignError}</Callout>}
    {reassignOpen&&<Card className="space-y-3 border-accent/35 p-4">
      <div className="space-y-0.5">
        <h3 className="text-sm font-semibold text-ink">Массовая замена исполнителя (неначатые наряды)</h3>
        <p className="text-xs text-muted">Переносит все неначатые наряды выбранного сотрудника из текущего списка на другого исполнителя.</p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs text-muted">Кого заменить
          <Select className="mt-1" value={fromExec} onChange={e=>setFromExec(e.target.value)} disabled={!!reassignProgress}>
            {assigneeOptions.map(([id,info])=><option key={id} value={id}>{info.name}</option>)}
          </Select>
        </label>
        <label className="text-xs text-muted">На кого перенести
          <Select className="mt-1" value={toExec} onChange={e=>setToExec(e.target.value)} disabled={!!reassignProgress}>
            {assigneeOptions.map(([id,info])=><option key={id} value={id}>{info.name}</option>)}
          </Select>
        </label>
        <Button size="sm" disabled={!!reassignProgress||!fromExec||!toExec||fromExec===toExec||!reassignableTasks.length} onClick={()=>void runBulkReassign()}>
          {reassignProgress||`Переназначить (${reassignableTasks.length})`}
        </Button>
        <Button size="sm" variant="ghost" disabled={!!reassignProgress} onClick={()=>setReassignOpen(false)}>Закрыть</Button>
      </div>
    </Card>}
    <CreateDirectOrderModal open={createOpen} timezone={timezone} onClose={()=>setCreateOpen(false)} onCreated={bundle=>{
      setCreateOpen(false);
      setCreatedOrder({id:bundle.task.id,code:bundle.task.code,title:bundle.task.title});
      setReloadNonce(n=>n+1);
    }}/>
    <Card className="fr-register">
      <div className="fr-register-tabs" aria-label="Фильтр нарядов">{primaryFilters.map(item=><FilterChip key={item.value} active={filter===item.value} onClick={()=>changeFilter(item.value)}>{item.label}<span className="fr-tab-count">{all.filter(task=>matchesTaskFilter(task,item.value)).length}</span></FilterChip>)}</div>
      <div className="flex flex-wrap items-center gap-1.5 px-4 pb-1" aria-label="Быстрый фильтр по срокам">
        {([
          ["all","Все даты"],
          ["today","Сегодня"],
          ["week","Эта неделя"],
          ["overdue","Просрочено"],
        ] as const).map(([key,label])=>(
          <button
            key={key}
            type="button"
            onClick={()=>setTimePreset(key)}
            className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
              timePreset===key
                ? "bg-[#113834] text-[#9bf0e4]"
                : "border border-[#1a2a31] bg-[#0e181d] text-muted hover:text-ink"
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="fr-register-tools"><Input aria-label="Поиск нарядов" value={search} onChange={event=>update("q",event.target.value,true)} placeholder="Поиск по коду, работе, оборудованию или сотруднику" leadingIcon={<Icon name="search" size={16}/>}/>
        {assigneeOptions.length>0&&<Select aria-label="Исполнитель" value={assignee} onChange={event=>update("assignee",event.target.value)}><option value="">Все исполнители ({all.filter(t=>t.state!=="cancelled"&&t.assignees.length>0).length})</option>{assigneeOptions.map(([id,info])=><option key={id} value={id}>{info.name} ({info.count})</option>)}</Select>}
        {options.length>0&&<Select aria-label="Оборудование" value={equipment} onChange={event=>update("equipment",event.target.value)}><option value="">Всё оборудование</option>{options.map(([id,name])=><option key={id} value={id}>{name}</option>)}</Select>}
      </div>
      {(date||due||equipment||assignee||search||filter!=="all"||timePreset!=="all")&&<div className="fr-active-filters"><span>Найдено: <strong>{tasks.length}</strong></span>{date&&<button type="button" onClick={()=>update("date","")}>Работы на {formatShortDate(date)} ×</button>}{due&&<button type="button" onClick={()=>update("due","")}>Срок {formatShortDate(due)} ×</button>}<button type="button" onClick={clear}>Сбросить фильтры</button></div>}
      {query.status==="loading"&&<LoadingState/>}{query.status==="error"&&<ErrorState description={query.error}/>}
      {query.status==="success"&&(tasks.length?<TaskTable items={visible}/>:<EmptyState title={all.length?"Заданий по фильтру нет":unissuedPlan?`План готов (${unissuedPlan.order_count||unissuedPlan.job_count} работ), но задания ещё не выданы`:"Заданий пока нет"} description={all.length?"Измените поиск или выберите «Все наряды».":unissuedPlan?"Откройте сохранённый план и нажмите «Выдать задания исполнителям».":"На текущем объекте пока нет выданных заданий."} action={all.length?<Button variant="secondary" onClick={clear}>Показать все наряды ({all.length})</Button>:unissuedPlan?<Link className={buttonClassName("primary")} to={`/planning?mode=documents&analysis=${unissuedPlan.analysis_id}&trainingVersion=${unissuedPlan.revision}`}>Открыть план и выдать задания →</Link>:undefined}/>) }
      {query.status==="success"&&tasks.length>0&&<nav className="fr-pagination" aria-label="Страницы заданий"><span className="text-xs text-muted tabular-nums">Показаны {(page-1)*25+1}–{Math.min(page*25,tasks.length)} из {tasks.length}</span>{pageCount>1&&<div><Button variant="secondary" disabled={page===1} onClick={()=>update("page",String(page-1))}>Предыдущая</Button><span className="tabular-nums text-xs text-muted">{page} / {pageCount}</span><Button variant="secondary" disabled={page===pageCount} onClick={()=>update("page",String(page+1))}>Следующая</Button></div>}</nav>}
    </Card>
  </div>;
}

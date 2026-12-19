import { useState } from "react";
import { readQueries } from "@/shared/api/readQueries";
import { procurementPlansQuery } from "@/shared/api/workbooks";
import { DEMO_MODE } from "@/shared/api/request";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { todayAt } from "@/shared/lib/format";
import { canOpenSection, hasPermission } from "@/shared/lib/roles";
import { useSession } from "@/shared/session/SessionContext";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { Button, buttonClassName } from "@/shared/ui/Button";
import { Link } from "react-router-dom";
import { DEMO_DATE, isOpenTask, isTaskOverdue, isUnassigned, taskWorkDate } from "@/shared/lib/operations";
import type { MaintenanceTask, Role } from "@/shared/types/domain";
import { DailyActions } from '@/features/navigation/DailyActions';
import { WorkdayHeading, WorkdayUpcoming, type WorkdaySignal } from '@/features/navigation/Workday';
import { ChiefWorkdayTimeline } from '@/features/navigation/ChiefWorkdayTimeline';
import { AssignedByExecutors } from '@/features/navigation/AssignedByExecutors';
import { WorkdayAssistant } from '@/features/assistant/WorkdayAssistant';
import {SavedTrainingPlans} from '@/features/planning/SavedTrainingPlans';

const firstProcurementPage = procurementPlansQuery(0);

function taskSignals(role: Role | undefined, tasks: MaintenanceTask[], planned: number, calendarPath: string): WorkdaySignal[] {
  const late = {label:"Просрочено ТО",value:tasks.filter(isTaskOverdue).length,to:"/tasks?status=overdue",tone:"danger" as const};
  const unassigned = {label:"Без исполнителя",value:tasks.filter(isUnassigned).length,to:"/tasks?status=unassigned",tone:"warning" as const};
  switch (role) {
    case "director":
      return [{label:"ТО по графику",value:planned,to:calendarPath}, late];
    case "chief_engineer": {
      const equipment = new Set(tasks.filter(task => task.equipmentId && isTaskOverdue(task)).map(task => task.equipmentId));
      return [late, {label:"Единиц с просрочкой",value:equipment.size,tone:"warning"}, unassigned,
        {label:"К приёмке",value:tasks.filter(task => task.state==="submitted").length,to:"/quality",tone:"warning"}];
    }
    case "engineer":
      return [
        {label:"В работе",value:tasks.filter(task => task.state==="in_progress").length,to:"/tasks?status=in_progress"},
        {label:"К приёмке",value:tasks.filter(task => task.state==="submitted").length,to:"/tasks?status=submitted",tone:"warning"},
        {label:"На доработке",value:tasks.filter(task => task.state==="rework_required").length,to:"/tasks?status=rework_required",tone:"danger"},
      ];
    case "dispatcher":
      return [unassigned, late, {label:"Назначено",value:tasks.filter(task => task.state==="assigned").length,to:"/tasks?status=assigned"}];
    default:
      return [];
  }
}

export function DispatcherPage() {
  const {profile}=useSession();
  const timezone=profile?.timezone??"Asia/Yekaterinburg";
  const today=DEMO_MODE?DEMO_DATE:todayAt(timezone);
  const role=profile?.role;
  const admin=role==="admin", director=role==="director";
  const chief=hasPermission(profile,"engineering_workspace");
  const [taskAttempt, setTaskAttempt] = useState(0);
  const canTasks=canOpenSection(role,"tasks"), canCalendar=canOpenSection(role,"calendar");
  const query=useApiQuery(canTasks?readQueries.tasks.load:()=>Promise.resolve([]),
    [canTasks,taskAttempt],undefined,canTasks?readQueries.tasks.key:undefined);
  const workforce=useApiQuery(()=>admin&&!DEMO_MODE?readQueries.workforce.load():Promise.resolve(null),[admin],undefined,admin&&!DEMO_MODE?readQueries.workforce.key:undefined);
  const procurement=useApiQuery(director&&!DEMO_MODE?firstProcurementPage.load:()=>Promise.resolve(null),
    [director],undefined,director&&!DEMO_MODE?firstProcurementPage.key:undefined);
  const tasks=query.data??[], open=tasks.filter(isOpenTask);
  const title=director?"Обзор объекта":chief?"С чего начнём рабочий день?":admin?"Рабочее пространство":role==="engineer"?"Рабочий день инженера":"Рабочий день диспетчера";
  const upcoming=chief ? [] : open.map(task=>({task, date:taskWorkDate(task,timezone)??""}))
    .filter(({date})=>date>=today)
    .sort((a,b)=>a.date.localeCompare(b.date)||(a.task.scheduledStart??"z").localeCompare(b.task.scheduledStart??"z"))
    .map(({task})=>task);
  const calendarPath=`/calendar?date=${today}`;
  const signals=query.status==="success"&&canTasks
    ? taskSignals(role,tasks,upcoming.filter(task=>task.scheduledStart&&task.state!=="submitted").length,calendarPath) : [];
  const planCount=procurement.data?.total;
  if (typeof planCount==="number") signals.unshift({label:"Планы закупок",value:planCount,to:"/procurement"});
  if (workforce.data?.applications) signals.push({label:"Заявки на доступ",value:workforce.data.applications.length,to:"/settings/workforce?view=access",tone:"warning"});
  if (workforce.data?.staff) signals.push({label:"Активные сотрудники",value:workforce.data.staff.filter(person=>person.is_active).length,to:"/settings/workforce"});
  if(role==='chief_engineer')return <div className="fr-overview space-y-6">
    <WorkdayHeading title="Рабочий день" description={profile?.siteName} label="Показатели рабочего дня" signals={tasks.length?signals.filter(signal=>signal.value>0):[]}/>
    {!DEMO_MODE&&<SavedTrainingPlans home/>}
    <div className="flex flex-wrap gap-2">
      {canTasks&&<Link to="/tasks" className={buttonClassName('secondary')}>Наряды и назначения</Link>}
      {canOpenSection(role,'quality')&&<Link to="/quality" className={buttonClassName('secondary')}>Приёмка работ</Link>}
    </div>
    {query.status==='loading'&&<LoadingState/>}
    {query.status==='error'&&<ErrorState description={query.error} action={<Button variant="secondary" onClick={()=>setTaskAttempt(attempt=>attempt+1)}>Повторить</Button>}/>}
    {query.status==='success'&&(tasks.length>0?<>
      <AssignedByExecutors tasks={tasks} timezone={timezone}/>
      <ChiefWorkdayTimeline query={query} today={today} timezone={timezone} canCalendar={canCalendar}
        onRetry={()=>setTaskAttempt(attempt=>attempt+1)}/>
    </>:<p className="text-sm text-muted">Назначенных заданий пока нет. После выпуска и выдачи графика работы появятся у исполнителей.</p>)}
    <DailyActions/>
    <WorkdayAssistant/>
  </div>;
  return <div className="fr-overview space-y-6">
    <WorkdayHeading title={title} description={profile?.siteName} label="Показатели рабочего дня" signals={signals}/>
    {!DEMO_MODE&&hasPermission(profile,'edit_source_workbook')&&hasPermission(profile,'edit_plan')&&
      <SavedTrainingPlans home/>}
    <WorkdayAssistant/>
    {chief&&query.status==="success"&&tasks.length>0&&<AssignedByExecutors tasks={tasks} timezone={timezone}/>}
    {chief
      ? <ChiefWorkdayTimeline query={query} today={today} timezone={timezone} canCalendar={canCalendar}
          onRetry={()=>setTaskAttempt(attempt=>attempt+1)}/>
      : !admin && (query.status==="success"
        ? <WorkdayUpcoming tasks={upcoming} link={canCalendar?calendarPath:undefined} linkText="Открыть график"/>
        : query.status==="loading" ? <LoadingState label="Загрузка рабочего дня"/>
          : <ErrorState description={query.error} action={<Button variant="secondary" onClick={()=>setTaskAttempt(attempt=>attempt+1)}>Повторить</Button>}/>)}
    <DailyActions/>
  </div>;
}

import { useState } from "react";
import { Link } from "react-router-dom";
import { readQueries } from "@/shared/api/readQueries";
import { procurementPlansQuery } from "@/shared/api/workbooks";
import { DEMO_MODE } from "@/shared/api/request";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { todayAt } from "@/shared/lib/format";
import { canOpenSection, hasPermission, isChiefEquivalent } from "@/shared/lib/roles";
import { useSession } from "@/shared/session/SessionContext";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { Button } from "@/shared/ui/Button";
import { Icon } from "@/shared/ui/Icon";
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
      return [late, {label:"Единиц с просрочкой",value:equipment.size,tone:"warning"}, unassigned];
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
  const chiefEquivalent=isChiefEquivalent(profile);
  const admin=role==="admin", director=role==="director"&&!chiefEquivalent;
  const chief=hasPermission(profile,"engineering_workspace");
  const [taskAttempt, setTaskAttempt] = useState(0);
  const canTasks=canOpenSection(profile,"tasks"), canCalendar=canOpenSection(profile,"calendar");
  const query=useApiQuery(canTasks?readQueries.tasks.load:()=>Promise.resolve([]),
    [canTasks,taskAttempt],undefined,canTasks?readQueries.tasks.key:undefined);
  const workforce=useApiQuery(()=>admin&&!DEMO_MODE?readQueries.workforce.load():Promise.resolve(null),[admin],undefined,admin&&!DEMO_MODE?readQueries.workforce.key:undefined);
  const procurement=useApiQuery(director&&!DEMO_MODE?firstProcurementPage.load:()=>Promise.resolve(null),
    [director],undefined,director&&!DEMO_MODE?firstProcurementPage.key:undefined);
  const tasks=query.data??[], open=tasks.filter(isOpenTask);
  const title=director?"Обзор объекта":chief?"Рабочий день":admin?"Рабочее пространство":role==="engineer"?"Рабочий день инженера":"Рабочий день диспетчера";
  const upcoming=chief ? [] : open.map(task=>({task, date:taskWorkDate(task,timezone)??""}))
    .filter(({date})=>date>=today)
    .sort((a,b)=>a.date.localeCompare(b.date)||(a.task.scheduledStart??"z").localeCompare(b.task.scheduledStart??"z"))
    .map(({task})=>task);
  const calendarPath=`/calendar?date=${today}`;
  const signals=query.status==="success"&&canTasks
    ? taskSignals(chiefEquivalent?"chief_engineer":role,tasks,upcoming.filter(task=>task.scheduledStart&&task.state!=="submitted").length,calendarPath) : [];
  const planCount=procurement.data?.total;
  if (typeof planCount==="number") signals.unshift({label:"Планы закупок",value:planCount,to:"/procurement"});
  if (workforce.data?.applications) signals.push({label:"Заявки на доступ",value:workforce.data.applications.length,to:"/settings/workforce?view=access",tone:"warning"});
  if (workforce.data?.staff) signals.push({label:"Активные сотрудники",value:workforce.data.staff.filter(person=>person.is_active).length,to:"/settings/workforce"});
  const activeTasks = open;
  const overdueCount = activeTasks.filter(isTaskOverdue).length;
  const submittedCount = activeTasks.filter(t => t.state === "submitted").length;
  const unassignedCount = activeTasks.filter(isUnassigned).length;
  const inProgressCount = activeTasks.filter(t => t.state === "in_progress").length;

  if (!DEMO_MODE && chiefEquivalent) {
    const nextJobs = [...activeTasks]
      .sort((a, b) => (a.scheduledStart ?? a.mandatoryDueDate ?? "z").localeCompare(b.scheduledStart ?? b.mandatoryDueDate ?? "z"))
      .slice(0, 5);
    const attentionItems: { title: string; subtitle: string; to: string; tone: "danger" | "warning" | "accent" }[] = [];
    if (overdueCount > 0) {
      attentionItems.push({
        title: `Просрочено нарядов: ${overdueCount}`,
        subtitle: "Требуется перераспределение или закрытие",
        to: "/tasks?status=overdue",
        tone: "danger",
      });
    }
    if (submittedCount > 0) {
      attentionItems.push({
        title: `Ожидают приёмки: ${submittedCount}`,
        subtitle: "Проверьте фотоотчёты и чек-листы исполнителей",
        to: "/quality",
        tone: "warning",
      });
    }
    if (unassignedCount > 0) {
      attentionItems.push({
        title: `Наряды без исполнителя: ${unassignedCount}`,
        subtitle: "Назначьте техников на свободные смены",
        to: "/tasks?status=unassigned",
        tone: "warning",
      });
    }
    attentionItems.push(
      {
        title: "Проверить загрузку смен и рекомендации",
        subtitle: "Матрица планирования, пиковые смены и автовыравнивание в Excel",
        to: "/planning",
        tone: "accent",
      },
      {
        title: "Проверить инженерную модель объекта",
        subtitle: "Паспорта оборудования, зоны обслуживания и сверка инвентарных номеров",
        to: "/equipment",
        tone: "accent",
      },
    );

    const kpiCards = [
      {
        label: "Работы по объекту",
        value: activeTasks.length,
        hint: inProgressCount > 0 ? `${inProgressCount} в работе` : "В активном плане ТО",
        to: "/tasks",
        accent: "text-accent",
        dot: "bg-accent",
      },
      {
        label: "Просроченные",
        value: overdueCount,
        hint: overdueCount > 0 ? "Требуют внимания" : "Отклонений нет",
        to: "/tasks?status=overdue",
        accent: overdueCount > 0 ? "text-danger" : "text-ink",
        dot: overdueCount > 0 ? "bg-danger" : "bg-line-strong",
      },
      {
        label: "К приёмке",
        value: submittedCount,
        hint: submittedCount > 0 ? "Ожидают проверки" : "Очередь чиста",
        to: "/quality",
        accent: submittedCount > 0 ? "text-warning" : "text-success",
        dot: submittedCount > 0 ? "bg-warning" : "bg-success",
      },
      {
        label: "Без исполнителя",
        value: unassignedCount,
        hint: unassignedCount > 0 ? "Нужно назначить" : "Все распределены",
        to: "/tasks?status=unassigned",
        accent: unassignedCount > 0 ? "text-warning" : "text-ink",
        dot: unassignedCount > 0 ? "bg-warning" : "bg-line-strong",
      },
    ];

    return (
      <div className="fr-overview mx-auto max-w-[1040px] space-y-8">
        {/* Exact Stitch Screen 1 Left-Aligned Hero */}
        <section className="space-y-4 pt-1">
          <div className="space-y-1">
            <div className="inline-flex items-center gap-1.5 text-xs font-medium text-accent">
              <Icon name="assistant" size={16} />
              <span>Операционный центр FixRate AI</span>
            </div>
            <h1 className="text-3xl font-semibold tracking-tight text-ink sm:text-[36px] sm:leading-[44px]">
              Рабочий день
            </h1>
          </div>

          <WorkdayAssistant />

          {/* Exact Stitch Screen 1 Four Interactive Action Cards */}
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            <Link
              to="/documents"
              className="flex items-center gap-3 rounded-xl border border-[#1a2a31] bg-[#101c22] p-3.5 text-left transition hover:border-[#253942] hover:bg-[#142329]"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#113834] text-[#9bf0e4]">
                <Icon name="report" size={18} />
              </span>
              <span className="text-[13.5px] font-medium text-ink leading-snug">Загрузить документы</span>
            </Link>
            <Link
              to="/planning"
              className="flex items-center gap-3 rounded-xl border border-[#1a2a31] bg-[#101c22] p-3.5 text-left transition hover:border-[#253942] hover:bg-[#142329]"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#113834] text-[#9bf0e4]">
                <Icon name="calendar" size={18} />
              </span>
              <span className="text-[13.5px] font-medium text-ink leading-snug">Подготовить график ТО</span>
            </Link>
            <Link
              to="/planning"
              className="flex items-center gap-3 rounded-xl border border-[#1a2a31] bg-[#101c22] p-3.5 text-left transition hover:border-[#253942] hover:bg-[#142329]"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#113834] text-[#9bf0e4]">
                <Icon name="forecast" size={18} />
              </span>
              <span className="text-[13.5px] font-medium text-ink leading-snug">Проверить нагрузку</span>
            </Link>
            <Link
              to="/tasks?status=overdue"
              className="flex items-center gap-3 rounded-xl border border-[#1a2a31] bg-[#101c22] p-3.5 text-left transition hover:border-[#253942] hover:bg-[#142329]"
            >
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#341619] text-[#f7b5b7]">
                <Icon name="clock" size={18} />
              </span>
              <span className="text-[13.5px] font-medium text-ink leading-snug">Посмотреть просрочки</span>
            </Link>
          </div>
        </section>

        {/* Exact Stitch Screen 1 Compact KPI Strip */}
        <section aria-label="Ключевые показатели объекта" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {kpiCards.map(card => (
            <Link
              key={card.label}
              to={card.to}
              className="group flex flex-col gap-1.5 rounded-xl border border-[#1a2a31] bg-[#101c22] p-4 transition hover:border-[#253942] hover:bg-[#142329]"
            >
              <span className="text-xs font-medium text-muted">{card.label}</span>
              <div className="flex items-baseline justify-between gap-2">
                <span className={`text-2xl font-semibold tabular-nums ${card.accent}`} data-metric>
                  {query.status === "loading" ? "—" : card.value}
                </span>
                <span className="truncate text-xs text-muted group-hover:text-ink-soft">{card.hint}</span>
              </div>
            </Link>
          ))}
        </section>

        {/* Exact Stitch Screen 1 Two-Column Split: Требует внимания + Ближайшие работы */}
        <section className="grid gap-4 lg:grid-cols-2">
          <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[15px] font-semibold text-ink">Требует внимания</h2>
              <span className="rounded-md bg-[#142329] px-2 py-0.5 text-xs font-medium text-accent tabular-nums">
                {attentionItems.length}
              </span>
            </div>
            <div className="space-y-2">
              {attentionItems.map(item => (
                <Link
                  key={item.title}
                  to={item.to}
                  className="flex items-start justify-between gap-3 rounded-lg border border-[#1a2a31] bg-[#142329]/70 p-3 transition hover:border-[#253942] hover:bg-[#142329]"
                >
                  <div className="flex items-start gap-2.5 min-w-0">
                    <span
                      className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${
                        item.tone === "danger" ? "bg-danger" : item.tone === "warning" ? "bg-warning" : "bg-accent"
                      }`}
                    />
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-ink">{item.title}</div>
                      <div className="mt-0.5 text-xs text-muted">{item.subtitle}</div>
                    </div>
                  </div>
                  <span className="text-xs font-medium text-accent shrink-0">→</span>
                </Link>
              ))}
            </div>
          </div>

          <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-5 space-y-3">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[15px] font-semibold text-ink">Ближайшие работы</h2>
              <Link to="/tasks" className="text-xs font-medium text-accent hover:underline">
                Все задания →
              </Link>
            </div>
            {query.status === "loading" ? (
              <LoadingState />
            ) : query.status === "error" ? (
              <ErrorState description={query.error} />
            ) : !nextJobs.length ? (
              <p className="text-sm text-muted">Пока нет запланированных работ. Загрузите Excel-график в разделе «Документы».</p>
            ) : (
              <ul className="divide-y divide-[#1a2a31]">
                {nextJobs.map(job => (
                  <li key={job.id}>
                    <Link
                      to={`/tasks/${encodeURIComponent(job.id)}`}
                      className="flex items-center justify-between gap-3 py-2.5 text-sm transition hover:text-accent"
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <span className="shrink-0 font-mono text-xs text-muted tabular-nums">
                          {job.scheduledStart ? job.scheduledStart.slice(11, 16) : job.mandatoryDueDate?.slice(5, 10) ?? ""}
                        </span>
                        <div className="min-w-0">
                          <div className="truncate font-medium text-ink">{job.title}</div>
                          <div className="truncate text-xs text-muted">
                            <span className="font-mono text-accent">{job.code}</span>
                            {job.equipmentName && ` · ${job.equipmentName}`}
                          </div>
                        </div>
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>

        <SavedTrainingPlans home />
        {query.status==='success'&&tasks.length>0&&<AssignedByExecutors tasks={tasks} timezone={timezone}/>}
      </div>
    );
  }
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

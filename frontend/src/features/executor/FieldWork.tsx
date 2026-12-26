import { Link } from "react-router-dom";
import { dateLabel, isTaskOverdue, taskWorkDate } from "@/shared/lib/operations";
import { formatDate } from "@/shared/lib/format";
import { useSiteDateTime } from "@/shared/lib/useSiteDateTime";
import { Button, buttonClassName } from "@/shared/ui/Button";
import { Icon } from "@/shared/ui/Icon";
import { EmptyState, ErrorState, LoadingState } from "@/shared/ui/States";
import { OverdueBadge, TaskStateBadge } from "@/shared/ui/StatusBadge";
import type { MaintenanceTask } from "@/shared/types/domain";
import type { ApiQuery } from "@/shared/lib/useApiQuery";
import { WorkdaySignals, type WorkdaySignal } from "@/features/navigation/Workday";
import { WorkdayAssistant } from "@/features/assistant/WorkdayAssistant";

export const fieldTaskPath = (id: string) => `/executor/tasks/${encodeURIComponent(id)}`;

export function FieldHeading({ eyebrow, title, caption, workday = false }: { eyebrow?: string; title: string; caption?: string; workday?: boolean }) {
  return <header className={workday ? "field-heading field-workday-heading" : "field-heading"}>
    {eyebrow && <p className="field-eyebrow">{eyebrow}</p>}
    <h1>{title}</h1>
    {caption && <p className="field-caption">{caption}</p>}
  </header>;
}

export function FieldTaskCard({ task, primary = false }: { task: MaintenanceTask; primary?: boolean }) {
  const dateTime = useSiteDateTime();
  const description = task.scheduledStart ? dateTime(task.scheduledStart)
    : task.mandatoryDueDate ? `Срок: ${formatDate(task.mandatoryDueDate)}` : "Время не назначено";
  const action = task.state === "in_progress" ? "Продолжить работу"
    : task.state === "rework_required" ? "Открыть замечания" : "Открыть задание";
  return <article className={`field-task${primary ? " field-task--primary" : ""}`}>
    <div className="field-task-status">
      <TaskStateBadge state={task.state} />{isTaskOverdue(task) && <OverdueBadge />}
    </div>
    {primary ? <h2>{task.title}</h2>
      : <h2><Link to={fieldTaskPath(task.id)}>{task.title}<Icon name="chevron" size={18} /></Link></h2>}
    <p><Icon name="equipment" size={16} />{task.equipmentName}</p>
    <p><Icon name="clock" size={16} />{description}</p>
    {primary && <Link to={fieldTaskPath(task.id)} className={buttonClassName("primary")}>
      {action}<Icon name="chevron" size={18} />
    </Link>}
  </article>;
}

export function FieldLoadError({ retry }: { retry: () => void }) {
  return <ErrorState title="Не удалось открыть задания" description="Проверьте соединение и повторите загрузку."
    action={<Button variant="secondary" onClick={retry}>Повторить</Button>} />;
}

export function FieldDay({ query, today, timezone, site, retry, signals }: {
  query: ApiQuery<MaintenanceTask[]>; today: string; timezone: string; site?: string; retry: () => void; signals: WorkdaySignal[];
}) {
  const tasks = query.data ?? [];
  const work = tasks.filter(t => t.state === "in_progress" || t.state === "assigned" || t.state === "rework_required");
  const dated = work.map(task => ({ task, day: taskWorkDate(task, timezone) }))
    .filter(row => row.day !== null && row.day >= today)
    .sort((a,b) => a.day!.localeCompare(b.day!) || (a.task.scheduledStart ?? "z").localeCompare(b.task.scheduledStart ?? "z"));
  const todayRows = dated.filter(row => row.day === today);
  const rework = work.filter(task => task.state === "rework_required");
  const late = work.filter(isTaskOverdue);
  const primary = work.find(task => task.state === "in_progress") ?? rework[0] ?? late[0] ?? dated[0]?.task ?? work[0];
  const subsequent = (todayRows.length ? todayRows : dated).filter(({task}) => task.id !== primary?.id).slice(0,3);
  return <div className="field-page field-workday">
    <div className="field-workday-intro">
      <FieldHeading workday eyebrow={dateLabel(today,{ weekday:"long", day:"numeric", month:"long" })} title="Мой день" caption={site} />
      <WorkdaySignals label="Мои задания" signals={signals}/>
    </div>
    {query.status === "loading" && <LoadingState label="Загружаем задания…" />}
    {query.status === "error" && <FieldLoadError retry={retry} />}
    {query.status === "success" && (
      primary ? <FieldTaskCard task={primary} primary />
        : <EmptyState title="Нет работ к выполнению" description="Новое задание появится здесь после назначения."
            action={<Link to="/executor/tasks?queue=all" className={buttonClassName("secondary")}>Все задания</Link>}/>
    )}
    <WorkdayAssistant/>
    {query.status === "success" && (
      <section className="field-section" aria-label="Ближайшие задания">
        <div className="field-section-heading"><h2>{todayRows.length ? "Далее сегодня" : "Далее по расписанию"}</h2>
          <Link to="/calendar">Календарь <Icon name="chevron" size={15} /></Link></div>
        {subsequent.length ? subsequent.map(({task}) => <FieldTaskCard key={task.id} task={task} />)
          : <p className="field-caption">Других работ в ближайшем расписании нет.</p>}
      </section>
    )}
  </div>;
}

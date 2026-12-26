import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { dateTimeFormatter } from "@/shared/lib/dateTimeFormatter";
import { formatShortDate } from "@/shared/lib/format";
import type { MaintenanceTask } from "@/shared/types/domain";
import { buttonClassName } from "@/shared/ui/Button";
import { TaskStateBadge } from "@/shared/ui/StatusBadge";

interface ExecutorSummary {
  id: string;
  name: string;
  total: number;
  inProgress: number;
  submitted: number;
  accepted: number;
}

export function AssignedByExecutors({
  tasks,
  timezone,
}: {
  tasks: MaintenanceTask[];
  timezone: string;
}) {
  const [selectedExecutor, setSelectedExecutor] = useState<string>("all");
  const [limit, setLimit] = useState<number>(12);

  const activeTasks = useMemo(
    () =>
      tasks
        .filter(t => t.state !== "cancelled" && t.assignees.length > 0)
        .sort(
          (a, b) =>
            (a.scheduledStart ?? "z").localeCompare(b.scheduledStart ?? "z") ||
            a.code.localeCompare(b.code),
        ),
    [tasks],
  );

  const executors = useMemo<ExecutorSummary[]>(() => {
    const map = new Map<string, ExecutorSummary>();
    for (const t of activeTasks) {
      for (const person of t.assignees) {
        let entry = map.get(person.executorId);
        if (!entry) {
          entry = {
            id: person.executorId,
            name: person.name,
            total: 0,
            inProgress: 0,
            submitted: 0,
            accepted: 0,
          };
          map.set(person.executorId, entry);
        }
        entry.total += 1;
        if (t.state === "in_progress" || t.state === "rework_required") entry.inProgress += 1;
        if (t.state === "submitted") entry.submitted += 1;
        if (t.state === "accepted") entry.accepted += 1;
      }
    }
    return [...map.values()].sort((a, b) => a.name.localeCompare(b.name, "ru"));
  }, [activeTasks]);

  if (!activeTasks.length) return null;

  const filtered =
    selectedExecutor === "all"
      ? activeTasks
      : activeTasks.filter(t => t.assignees.some(a => a.executorId === selectedExecutor));

  const dtFormat = dateTimeFormatter("ru-RU", {
    timeZone: timezone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });

  const allRegistryLink =
    selectedExecutor === "all"
      ? "/tasks"
      : `/tasks?assignee=${encodeURIComponent(selectedExecutor)}`;

  return (
    <section
      aria-label="Назначенные работы по исполнителям"
      className="space-y-4 rounded-2xl border border-line bg-white/[0.02] p-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Назначенные работы</h2>
          <p className="text-sm text-muted">
            Нарядов в работе и графике: <strong className="tabular-nums text-ink">{activeTasks.length}</strong>
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link className={buttonClassName("secondary")} to={allRegistryLink}>
            Все наряды · {filtered.length}
          </Link>
          <Link className={buttonClassName("primary")} to="/quality">
            На приёмке · {activeTasks.filter(t => t.state === "submitted").length}
          </Link>
        </div>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        <button
          type="button"
          aria-pressed={selectedExecutor === "all"}
          onClick={() => {
            setSelectedExecutor("all");
            setLimit(10);
          }}
          className="rounded-xl border border-line bg-white/[0.03] p-3.5 text-left transition hover:border-line-strong aria-pressed:border-accent aria-pressed:bg-accent/10"
        >
          <p className="text-xs font-medium text-muted">Все исполнители</p>
          <p className="mt-1 text-xl font-semibold tabular-nums text-ink">{activeTasks.length}</p>
          <p className="mt-1 text-xs text-ink-soft tabular-nums">
            К приёмке: {activeTasks.filter(t => t.state === "submitted").length} · Принято:{" "}
            {activeTasks.filter(t => t.state === "accepted").length}
          </p>
        </button>

        {executors.map(ex => (
          <button
            key={ex.id}
            type="button"
            aria-pressed={selectedExecutor === ex.id}
            onClick={() => {
              setSelectedExecutor(ex.id);
              setLimit(10);
            }}
            className="rounded-xl border border-line bg-white/[0.03] p-3.5 text-left transition hover:border-line-strong aria-pressed:border-accent aria-pressed:bg-accent/10"
          >
            <p className="text-xs font-semibold text-accent">{ex.name}</p>
            <p className="mt-1 text-xl font-semibold tabular-nums text-ink">{ex.total}</p>
            <p className="mt-1 text-xs text-ink-soft tabular-nums">
              В работе: {ex.inProgress} · Сдано: {ex.submitted} · Принято: {ex.accepted}
            </p>
          </button>
        ))}
      </div>

      <div className="divide-y divide-line rounded-xl border border-line bg-canvas/30">
        {filtered.slice(0, limit).map(task => {
          const targetPath = task.state === "submitted" ? `/quality/${task.id}` : `/tasks/${task.id}`;
          const when = task.scheduledStart ? dtFormat.format(new Date(task.scheduledStart)) : "По плану";
          return (
            <div
              key={task.id}
              className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 text-sm hover:bg-white/[0.025]"
            >
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted tabular-nums">
                  <span className="font-mono font-medium text-accent">{task.code}</span>
                  <span>·</span>
                  <span>Срок: <strong className="font-semibold text-ink-soft">{formatShortDate(task.mandatoryDueDate)}</strong></span>
                  <span>·</span>
                  <span>План: {when}</span>
                  <span>·</span>
                  <span className="font-medium text-ink-soft">
                    {task.assignees.map(a => a.name).join(", ")}
                  </span>
                </div>
                <Link to={targetPath} className="block break-words font-semibold text-ink hover:text-accent">
                  {task.title}
                </Link>
                {task.equipmentName && (
                  <p className="text-xs text-ink-soft">{task.equipmentName}</p>
                )}
              </div>
              <div className="flex items-center gap-3">
                <TaskStateBadge state={task.state} />
                <Link to={targetPath} className="text-xs font-semibold text-accent hover:underline">
                  {task.state === "submitted" ? "Принять →" : "Открыть →"}
                </Link>
              </div>
            </div>
          );
        })}
      </div>

      {filtered.length > limit && (
        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-sm">
          <button
            type="button"
            onClick={() => setLimit(n => n + 25)}
            className="font-semibold text-accent hover:underline"
          >
            Показать ещё (+25) · осталось {filtered.length - limit}
          </button>
          <Link to={allRegistryLink} className="text-muted hover:text-accent">
            Перейти в таблицу «Наряды» →
          </Link>
        </div>
      )}
    </section>
  );
}

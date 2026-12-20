import { useMemo, useState } from "react";
import { readQueries } from "@/shared/api/readQueries";
import { PerformanceOverview } from "@/features/analyst/AnalystPanels";
import { Link, Navigate, useLocation } from "react-router-dom";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { useSession } from "@/shared/session/SessionContext";
import type { MaintenanceTask } from "@/shared/types/domain";
import { PageHeader } from "@/shared/ui/PageHeader";
import { Button } from "@/shared/ui/Button";
import { Card } from "@/shared/ui/Card";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { TASK_LABELS } from "@/shared/ui/StatusBadge";
import { TaskTable } from "@/entities/task/TaskTable";
import { csvCell } from "@/shared/lib/exportCsv";
import { downloadBlob } from "@/shared/lib/workspaceDownload";
import { DirectorStatistics } from "@/features/analyst/DirectorStatistics";
export { csvCell } from "@/shared/lib/exportCsv";

function exportTasks(tasks: MaintenanceTask[]) {
  const rows = [
    ["Код", "Задание", "Оборудование", "Операция", "Статус", "Обязательный срок", "Происхождение"],
    ...tasks.map(task => [
      task.code,
      task.title,
      task.equipmentName,
      task.operationCode,
      TASK_LABELS[task.state],
      task.mandatoryDueDate,
      task.dataOrigin,
    ]),
  ];
  const contents = `\ufeff${rows.map(row => row.map(csvCell).join(";")).join("\r\n")}\r\n`;
  downloadBlob(new Blob([contents], { type: "text/csv;charset=utf-8" }), "fixrate-tasks.csv");
}

export function ReportsPage() {
  const { profile } = useSession();
  const location = useLocation();
  if (profile?.role === "director") {
    if (location.pathname.replace(/\/+$/, "") === "/reports") {
      return <Navigate to={{ pathname: "/statistics", search: location.search, hash: location.hash }} replace />;
    }
    return <DirectorStatistics exportTasks={exportTasks} />;
  }
  return <OperationalReports />;
}

function OperationalReports() {
  const {profile}=useSession();
  const query = useApiQuery(readQueries.tasks.load, [], undefined, readQueries.tasks.key);
  const allTasks = query.status === "success" ? query.data : [];
  const tasks = useMemo(() => allTasks.filter(t => t.state !== "cancelled"), [allTasks]);
  const [hoveredDay, setHoveredDay] = useState<string | null>(null);

  const acceptedCount = tasks.filter(t => t.state === "accepted").length;
  const inProgressCount = tasks.filter(t => t.state === "in_progress").length;
  const submittedCount = tasks.filter(t => t.state === "submitted").length;
  const assignedCount = tasks.filter(t => t.state === "assigned").length;
  const overdueCount = tasks.filter(t => t.isOverdue).length;

  // Daily load breakdown (sorted by date)
  const dailySeries = useMemo(() => {
    const map = new Map<string, { date: string; count: number; hours: number }>();
    for (const t of tasks) {
      const iso = (t.scheduledStart || t.mandatoryDueDate || "").slice(0, 10);
      if (!iso) continue;
      const cur = map.get(iso) ?? { date: iso, count: 0, hours: 0 };
      cur.count += 1;
      cur.hours += Number(t.normHours || 0);
      map.set(iso, cur);
    }
    return [...map.values()].sort((a, b) => a.date.localeCompare(b.date)).slice(0, 31);
  }, [tasks]);

  const maxDayHours = Math.max(0, ...dailySeries.map(d => d.hours));
  const avgDayHours = dailySeries.length
    ? dailySeries.reduce((s, d) => s + d.hours, 0) / dailySeries.length
    : 0;
  const activeDayPoint = dailySeries.find(d => d.date === hoveredDay) ?? dailySeries[0] ?? null;

  // Status donut segments
  const statusSegments = useMemo(() => {
    const raw = [
      { key: "assigned", label: "Назначено", value: assignedCount, color: "#65D8CA" },
      { key: "in_progress", label: "В работе", value: inProgressCount, color: "#5BB8E6" },
      { key: "submitted", label: "На приёмке", value: submittedCount, color: "#E5A94C" },
      { key: "accepted", label: "Принято", value: acceptedCount, color: "#4FD1A5" },
      { key: "other", label: "Другие статусы", value: tasks.length-assignedCount-inProgressCount-submittedCount-acceptedCount, color: "#9DAEB8" },
    ];
    const total = Math.max(1, raw.reduce((s, x) => s + x.value, 0));
    let offset = 0;
    return raw.map(seg => {
      const pct = (seg.value / total) * 100;
      const item = { ...seg, pct, offset };
      offset += pct;
      return item;
    });
  }, [assignedCount, inProgressCount, submittedCount, acceptedCount, tasks.length]);

  // Executor workload breakdown
  const executorLoad = useMemo(() => {
    const map = new Map<string, { name: string; count: number; hours: number }>();
    for (const t of tasks) {
      const names = t.assignees && t.assignees.length > 0 ? t.assignees.map(a => a.name) : ["Не назначен"];
      for (const name of names) {
        const cur = map.get(name) ?? { name, count: 0, hours: 0 };
        cur.count += 1;
        cur.hours += Number(t.normHours || 0);
        map.set(name, cur);
      }
    }
    return [...map.values()].sort((a, b) => b.hours - a.hours || b.count - a.count);
  }, [tasks]);
  const maxExecHours = Math.max(0, ...executorLoad.map(e => e.hours)) || 1;

  // Top operations breakdown (group by normalized title so repeated shifts aggregate cleanly)
  const operations = useMemo(() => {
    const grouped = new Map<string, { title: string; count: number; hours: number }>();
    for (const task of tasks) {
      const title = [task.operationCode,task.title || "Без названия"].filter(Boolean).join(" · ").trim();
      const key = title.toLowerCase();
      const cur = grouped.get(key) ?? { title, count: 0, hours: 0 };
      cur.count += 1;
      cur.hours += Number(task.normHours || 0);
      grouped.set(key, cur);
    }
    return [...grouped.values()].sort((a, b) => b.hours - a.hours || b.count - a.count);
  }, [tasks]);
  const maxOpHours = Math.max(0, ...operations.map(o => o.hours)) || 1;

  const kpis = [
    { label: "Всего нарядов", value: tasks.length, hint: "Без отменённых", to: "/tasks?status=all", tone: "text-accent" },
    { label: "Принято", value: acceptedCount, hint: `${tasks.length ? Math.round((acceptedCount / tasks.length) * 100) : 0}% выполнения`, to: "/tasks?status=accepted", tone: "text-success" },
    { label: "В работе / на приёмке", value: inProgressCount + submittedCount, hint: `${submittedCount} ждут проверки`, to: profile?.role==='dispatcher'?'/tasks?status=submitted':'/quality', tone: "text-warning" },
    { label: "Просрочено", value: overdueCount, hint: overdueCount > 0 ? "Требует внимания" : "Отклонений нет", to: "/tasks?status=overdue", tone: overdueCount > 0 ? "text-danger" : "text-ink" },
  ];

  return (
    <div className="space-y-6 ops-reports">
      <PageHeader
        title="Отчёты"
        description="Динамика нагрузки по дням, распределение статусов и загрузка исполнителей текущего объекта."
        actions={
          <Button
            variant="secondary"
            disabled={query.status !== "success" || !allTasks.length}
            onClick={() => exportTasks(allTasks)}
          >
            Выгрузить задания CSV
          </Button>
        }
      />

      {query.status === "loading" && <LoadingState label="Загрузка аналитики" />}
      {query.status === "error" && <ErrorState description={query.error} />}
      {query.status === "success" && (
        <>
          <p className="text-sm text-muted">В CSV: {allTasks.length}. <span>Количество доступных заданий, включая завершённые и отменённые.</span> В графиках учтены только известные часы. Без нормы: {tasks.filter(t=>!t.normHours).length}.</p>
          <div className="grid grid-cols-2 gap-3.5 lg:grid-cols-4">
            {kpis.map(item => (
              <Link
                key={item.label}
                to={item.to}
                className="flex flex-col gap-1.5 rounded-xl border border-[#1a2a31] bg-[#101c22] p-4 transition hover:border-[#253942] hover:bg-[#142329]"
              >
                <span className="text-xs font-medium text-muted">{item.label}</span>
                <div className="flex items-baseline justify-between gap-2">
                  <span className={`text-2xl font-semibold tabular-nums ${item.tone}`}>{item.value}</span>
                  <span className="truncate text-xs text-muted">{item.hint}</span>
                </div>
              </Link>
            ))}
          </div>

          {/* Chart 1: Full-Width Smooth Cubic Spline Area Chart */}
          <section className="rounded-2xl border border-[#1a2a31] bg-gradient-to-b from-[#132229]/90 to-[#101c22] p-5 sm:p-6 space-y-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-ink">Динамика нагрузки по дням</h2>
                <p className="mt-0.5 text-xs text-muted">
                  Плановые часы по сменам · среднее {avgDayHours.toFixed(1)} ч/день · пик {maxDayHours.toFixed(1)} ч
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-3 text-xs">
                <span className="inline-flex items-center gap-1.5 text-muted">
                  <span className="h-2 w-2 rounded-full bg-[#65d8ca]" /> Норма
                </span>
                <span className="inline-flex items-center gap-1.5 text-muted">
                  <span className="h-2 w-2 rounded-full bg-[#e5a94c]" /> Пик
                </span>
                {activeDayPoint && (
                  <div className="inline-flex items-center gap-2 rounded-lg border border-[#253942] bg-[#091115]/90 px-3 py-1.5 tabular-nums">
                    <span className="font-mono text-accent">{activeDayPoint.date.split("-").reverse().join(".")}</span>
                    <span className="text-[#253942]">·</span>
                    <strong className="text-ink">{activeDayPoint.hours.toFixed(1)} ч</strong>
                    <span className="text-muted">({activeDayPoint.count} шт.)</span>
                  </div>
                )}
              </div>
            </div>

            {!dailySeries.length ? (
              <p className="text-sm text-muted">Нет запланированных нарядов с датами для построения графика.</p>
            ) : (() => {
              const W = 1120;
              const H = 230;
              const padL = 42;
              const padR = 18;
              const padT = 26;
              const padB = 28;
              const plotW = W - padL - padR;
              const plotH = H - padT - padB;
              const yMax = Math.max(4, Math.ceil(maxDayHours * 1.18));
              const pts = dailySeries.map((d, idx) => {
                const val = d.hours;
                const x = padL + (dailySeries.length === 1 ? plotW / 2 : (idx / (dailySeries.length - 1)) * plotW);
                const y = padT + plotH - (val / yMax) * plotH;
                return { ...d, val, x, y, isPeak: val > avgDayHours * 1.25 };
              });
              // Smooth Catmull-Rom-style cubic Bézier spline
              let linePath = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
              for (let i = 0; i < pts.length - 1; i++) {
                const p0 = pts[i];
                const p1 = pts[i + 1];
                const cx = ((p0.x + p1.x) / 2).toFixed(1);
                linePath += ` C${cx},${p0.y.toFixed(1)} ${cx},${p1.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)}`;
              }
              const areaPath = `${linePath} L${pts[pts.length - 1].x.toFixed(1)},${(padT + plotH).toFixed(1)} L${pts[0].x.toFixed(1)},${(padT + plotH).toFixed(1)} Z`;
              const avgY = padT + plotH - (avgDayHours / yMax) * plotH;
              const ticks = [0, Math.round(yMax / 2), yMax];
              const activePt = pts.find(p => p.date === activeDayPoint?.date) ?? pts[0];

              return (
                <div className="w-full overflow-x-auto">
                  <svg viewBox={`0 0 ${W} ${H}`} className="h-[235px] w-full min-w-[680px]">
                    <defs>
                      <linearGradient id="frAreaGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor="#65D8CA" stopOpacity="0.32" />
                        <stop offset="65%" stopColor="#65D8CA" stopOpacity="0.08" />
                        <stop offset="100%" stopColor="#65D8CA" stopOpacity="0.0" />
                      </linearGradient>
                      <filter id="frLineGlow" x="-10%" y="-20%" width="120%" height="140%">
                        <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#65D8CA" floodOpacity="0.35" />
                      </filter>
                    </defs>
                    {ticks.map(t => {
                      const ty = padT + plotH - (t / yMax) * plotH;
                      return (
                        <g key={t}>
                          <line x1={padL} y1={ty} x2={W - padR} y2={ty} stroke="#1a2a31" strokeWidth="1" />
                          <text x={padL - 10} y={ty + 3.5} textAnchor="end" fill="#6d848d" fontSize="10.5" fontFamily="monospace">
                            {t} ч
                          </text>
                        </g>
                      );
                    })}
                    <line
                      x1={padL}
                      y1={avgY}
                      x2={W - padR}
                      y2={avgY}
                      stroke="#65D8CA"
                      strokeOpacity="0.35"
                      strokeWidth="1"
                      strokeDasharray="4 4"
                    />
                    <text x={W - padR - 4} y={avgY - 5} textAnchor="end" fill="#65D8CA" fillOpacity="0.7" fontSize="10" fontFamily="monospace">
                      ср. {avgDayHours.toFixed(1)} ч
                    </text>
                    <path d={areaPath} fill="url(#frAreaGrad)" />
                    <path
                      d={linePath}
                      fill="none"
                      stroke="#65D8CA"
                      strokeWidth="2.4"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      filter="url(#frLineGlow)"
                    />
                    {pts.map((p, idx) => {
                      const isActive = activePt?.date === p.date;
                      const showLabel = idx === 0 || idx === pts.length - 1 || idx % 2 === 0 || isActive;
                      return (
                        <g
                          key={p.date}
                          className="cursor-pointer"
                          onMouseEnter={() => setHoveredDay(p.date)}
                          onClick={() => setHoveredDay(p.date)}
                        >
                          <rect x={p.x - 16} y={padT} width={32} height={plotH + padB} fill="transparent" />
                          {isActive && (
                            <>
                              <line
                                x1={p.x}
                                y1={padT}
                                x2={p.x}
                                y2={padT + plotH}
                                stroke="#65D8CA"
                                strokeOpacity="0.32"
                                strokeWidth="1"
                                strokeDasharray="3 3"
                              />
                              <circle cx={p.x} cy={p.y} r="9" fill={p.isPeak ? "#E5A94C" : "#65D8CA"} fillOpacity="0.18" />
                            </>
                          )}
                          {(isActive || p.isPeak) && (
                            <circle
                              cx={p.x}
                              cy={p.y}
                              r={isActive ? 4.8 : 3.5}
                              fill={p.isPeak ? "#E5A94C" : "#65D8CA"}
                              stroke="#091115"
                              strokeWidth="1.75"
                            />
                          )}
                          {showLabel && (
                            <text
                              x={p.x}
                              y={H - 7}
                              textAnchor="middle"
                              fill={isActive ? "#65D8CA" : "#7e959e"}
                              fontSize="10.5"
                              fontWeight={isActive ? "600" : "400"}
                              fontFamily="monospace"
                            >
                              {p.date.slice(8, 10)}
                            </text>
                          )}
                        </g>
                      );
                    })}
                    {activePt && (() => {
                      const tipW = 104;
                      const tipX = Math.min(Math.max(activePt.x - tipW / 2, padL), W - padR - tipW);
                      const tipY = Math.max(4, activePt.y - 34);
                      return (
                        <g pointerEvents="none">
                          <rect x={tipX} y={tipY} width={tipW} height={22} rx="6" fill="#091115" stroke="#253942" strokeWidth="1" />
                          <text x={tipX + tipW / 2} y={tipY + 14.5} textAnchor="middle" fill="#EAF3F2" fontSize="10.5" fontFamily="monospace" fontWeight="600">
                            {activePt.hours.toFixed(1)} ч · {activePt.count} шт.
                          </text>
                        </g>
                      );
                    })()}
                  </svg>
                </div>
              );
            })()}
          </section>

          {/* Charts 2 & 3: Refined Status Donut + Executor Workload */}
          <div className="grid gap-5 lg:grid-cols-2">
            <section className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-5 space-y-4">
              <div>
                <h2 className="text-base font-semibold text-ink">Распределение по статусам</h2>
                <p className="mt-0.5 text-xs text-muted">Текущее состояние всех активных нарядов объекта</p>
              </div>
              <div className="flex flex-wrap items-center gap-6">
                <div className="relative h-36 w-36 shrink-0">
                  <svg viewBox="0 0 36 36" className="h-full w-full -rotate-90">
                    <circle cx="18" cy="18" r="14.5" fill="none" stroke="#1a2a31" strokeWidth="2.5" />
                    {statusSegments.map(
                      seg =>
                        seg.value > 0 && (
                          <circle
                            key={seg.key}
                            cx="18"
                            cy="18"
                            r="14.5"
                            fill="none"
                            stroke={seg.color}
                            strokeWidth="2.5"
                            strokeLinecap="round"
                            strokeDasharray={`${(seg.pct * 91.1) / 100} 91.1`}
                            strokeDashoffset={`${-(seg.offset * 91.1) / 100}`}
                          />
                        ),
                    )}
                  </svg>
                  <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
                    <span className="text-2xl font-semibold text-ink tabular-nums">{tasks.length}</span>
                    <span className="text-[11px] text-muted">нарядов</span>
                  </div>
                </div>
                <ul className="min-w-[180px] flex-1 space-y-2.5 text-xs">
                  {statusSegments.map(seg => (
                    <li key={seg.key} className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-2 text-ink-soft">
                        <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: seg.color }} />
                        {seg.label}
                      </span>
                      <span className="font-mono font-semibold text-ink tabular-nums">
                        {seg.value} <span className="font-normal text-muted">({Math.round(seg.pct)}%)</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            </section>

            <section className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-5 space-y-4">
              <div>
                <h2 className="text-base font-semibold text-ink">Нагрузка по исполнителям</h2>
                <p className="mt-0.5 text-xs text-muted">Распределение трудоёмкости и количества нарядов по сменам</p>
              </div>
              {!executorLoad.length ? (
                <p className="text-sm text-muted">Нет назначенных исполнителей.</p>
              ) : (() => {
                const totalExecHours = executorLoad.reduce((s, e) => s + e.hours, 0) || 1;
                return (
                  <ul className="space-y-4 text-xs">
                    {executorLoad.slice(0, 6).map((exec, idx) => {
                      const pct = Math.round(exec.hours / maxExecHours * 100);
                      const share = Math.round(exec.hours / totalExecHours * 100);
                      const initials = exec.name
                        .split(/\s+/)
                        .slice(0, 2)
                        .map(w => w[0])
                        .join("")
                        .toUpperCase();
                      return (
                        <li key={exec.name} className="space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="flex items-center gap-2.5 min-w-0">
                              <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-[#65d8ca]/30 bg-[#113834] font-mono text-[10.5px] font-semibold text-[#9bf0e4]">
                                {initials || `С${idx + 1}`}
                              </span>
                              <span className="truncate font-medium text-ink">{exec.name}</span>
                            </span>
                            <span className="shrink-0 font-mono text-ink-soft tabular-nums">
                              <strong className="text-accent">{exec.hours.toFixed(1)} ч</strong>
                              <span className="mx-1.5 text-muted">·</span>
                              {exec.count} шт.
                              <span className="ml-1.5 text-muted">({share}%)</span>
                            </span>
                          </div>
                          <div className="h-1.5 overflow-hidden rounded-full bg-[#1a2a31]">
                            <div
                              className="h-full rounded-full bg-gradient-to-r from-[#3fb8a8] to-[#7be8db]"
                              style={{ width: `${pct}%` }}
                            />
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                );
              })()}
            </section>
          </div>

          {/* Chart 4: Operations Breakdown */}
          <Card className="p-5 sm:p-6">
            <h2 className="ops-report-title">Задания по операциям ТО</h2>
            <p className="ops-report-caption">Топ повторяющихся и трудоёмких работ в активном плане объекта.</p>
            {operations.length ? (
              <ul className="space-y-3 pt-2 text-xs">
                {operations.map(item => (
                  <li key={item.title} className="space-y-1.5">
                    <div className="flex items-center justify-between gap-4">
                      <span className="truncate font-medium text-ink">{item.title}</span>
                      <span className="shrink-0 font-mono text-ink-soft tabular-nums">
                        <strong className="text-accent">{item.hours.toFixed(1)} ч</strong> · {item.count} шт.
                      </span>
                    </div>
                    <div className="h-1.5 overflow-hidden rounded-full bg-[#1a2a31]">
                      <div
                        className="h-full rounded-full bg-[#65d8ca]/80"
                        style={{ width: `${item.hours / maxOpHours * 100}%` }}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="ops-empty">Пока нет заданий для сводки.</p>
            )}
          </Card>

          <section aria-label="Показатели объектов и XLSX">
            <p className="mb-3 text-sm text-muted">
              Показатели ниже охватывают доступные объекты. Выбранный месяц применяется только к XLSX; CSV выше содержит текущий срез заданий.
            </p>
            <PerformanceOverview />
          </section>

          <Card className="overflow-hidden">
            <div className="border-b border-line px-5 py-4 sm:px-6">
              <h2 className="ops-report-title">Задания объекта</h2>
              <p className="ops-report-caption">
                Показаны первые {Math.min(10, tasks.length)} из {tasks.length}. Полный поиск и все записи — в реестре.
              </p>
              <Link className="fr-text-link" to="/tasks?status=all">
                Открыть все задания →
              </Link>
            </div>
            {tasks.length ? <TaskTable items={tasks.slice(0, 10)} /> : <p className="ops-empty">Заданий пока нет.</p>}
          </Card>
        </>
      )}
    </div>
  );
}

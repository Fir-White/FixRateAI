import { useId, useMemo, useRef, useState } from 'react';
import { exportSvgChartToPng } from '@/shared/lib/exportChartPng';
import type { Calendar } from './SourceCalendar';

type ChartJob = {
  id: string;
  day: number;
  duration: number;
  worker: number;
  kind: string;
};

type Props = {
  days: Calendar['days'];
  loads: number[];
  jobs: ChartJob[];
  capacity: number;
  workerCapacity?: number;
  workers?: number[];
  workerLabels?: Record<string, string>;
  workerLoads?: number[][];
  selectedDay: number;
  onSelectDay: (day: number) => void;
};

const fmtNum = (n: number) => n.toLocaleString('ru-RU', { maximumFractionDigits: 1 });
const fmtDur = (minutes: number) => {
  const total = Math.round(minutes);
  if (total < 60) return `${total} мин`;
  const h = Math.floor(total / 60);
  const rem = total % 60;
  return rem ? `${h} ч ${rem} мин` : `${h} ч`;
};

export function PlanLoadChart({ days, loads, jobs, capacity, workerCapacity = 0, workers = [], workerLabels = {}, workerLoads = [], selectedDay, onSelectDay }: Props) {
  const uid = useId().replace(/:/g, '');
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [tab, setTab] = useState<'days' | 'balance'>('days');
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);

  const jobsByDay = useMemo(() => {
    const map = new Map<number, number>();
    for (const j of jobs) map.set(j.day, (map.get(j.day) ?? 0) + 1);
    return map;
  }, [jobs]);

  const workerStats = useMemo(() => {
    const orderCount = new Map<number, number>();
    for (const j of jobs) orderCount.set(j.worker, (orderCount.get(j.worker) ?? 0) + 1);
    const slots = workers.length ? workers : [...new Set([...orderCount.keys(), ...jobs.map((j) => j.worker)])].sort((a, b) => a - b);
    const perWorker = workerCapacity || capacity;
    return slots.map((w, index) => {
      const mins = workerLoads.length
        ? workerLoads.reduce((sum, row) => sum + (row[index] ?? 0), 0)
        : jobs.filter((j) => j.worker === w).reduce((sum, j) => sum + j.duration, 0);
      const shifts = days.length;
      const cap = shifts * perWorker;
      const pct = cap > 0 ? (mins / cap) * 100 : 0;
      return {
        worker: w,
        label: workerLabels[String(w)] || `Сотрудник ${w}`,
        shifts,
        hours: mins / 60,
        orders: orderCount.get(w) ?? 0,
        pct,
      };
    });
  }, [days, jobs, capacity, workerCapacity, workers, workerLabels, workerLoads]);

  const kindStats = useMemo(() => {
    const byKind = new Map<string, { minutes: number; orders: number }>();
    let totalMinutes = 0;
    for (const j of jobs) {
      const k = j.kind || 'ТО';
      const cur = byKind.get(k) ?? { minutes: 0, orders: 0 };
      cur.minutes += j.duration;
      cur.orders += 1;
      byKind.set(k, cur);
      totalMinutes += j.duration;
    }
    return [...byKind.entries()]
      .map(([kind, stats]) => ({
        kind,
        hours: stats.minutes / 60,
        orders: stats.orders,
        share: totalMinutes > 0 ? (stats.minutes / totalMinutes) * 100 : 0,
      }))
      .sort((a, b) => b.hours - a.hours);
  }, [jobs]);

  const capHours = capacity / 60;
  const maxLoadHours = Math.max(capHours * 1.1, ...loads.map((m) => m / 60), 1);
  const yMax = Math.ceil(maxLoadHours / 2) * 2;
  const yTicks = [0, Math.round(yMax * 0.5), yMax];

  const activeIdx = hoveredIdx !== null ? hoveredIdx : Math.max(0, Math.min(days.length - 1, selectedDay - 1));
  const activeDay = days[activeIdx];
  const activeMin = loads[activeIdx] ?? 0;
  const activePct = capacity > 0 ? Math.round((activeMin / capacity) * 100) : 0;
  const activeFree = Math.max(0, capacity - activeMin);
  const activeOver = Math.max(0, activeMin - capacity);
  const activeJobsCount = jobsByDay.get(activeIdx + 1) ?? 0;

  const W = 940;
  const H = 172;
  const padL = 38;
  const padR = 12;
  const padT = 16;
  const padB = 24;
  const innerW = W - padL - padR;
  const innerH = H - padT - padB;
  const count = Math.max(days.length, 1);
  const step = innerW / count;
  const barW = Math.max(6, Math.min(14, step * 0.48));
  const yForHours = (h: number) => padT + innerH - (h / yMax) * innerH;
  const limitY = yForHours(capHours);

  return (
    <section
      aria-label="График загрузки плана ТО"
      className="min-w-0 space-y-4 rounded-2xl border border-[#1a2a31] bg-gradient-to-b from-[#132229]/90 to-[#101c22] px-6 py-5"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <h4 className="text-base font-semibold tracking-tight text-ink">Загрузка плана</h4>
          {tab === 'days' && activeDay && (
            <p className="flex flex-wrap items-center gap-x-2.5 text-xs text-muted tabular-nums">
              <span className="font-medium text-ink">{activeDay.date.split('-').reverse().join('.')}</span>
              <span>·</span>
              <span className="text-accent">Сотрудников: {workers.length || 1}</span>
              <span>·</span>
              <span>
                <strong className="font-medium text-ink-soft">{fmtDur(activeMin)}</strong> ({activePct}%)
              </span>
              <span>·</span>
              {activeOver > 0 ? (
                <span className="font-medium text-rose-400">+{fmtDur(activeOver)} сверх лимита</span>
              ) : (
                <span>запас {fmtDur(activeFree)}</span>
              )}
              <span>·</span>
              <span>{activeJobsCount} нарядов</span>
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div
            role="tablist"
            aria-label="Режим графика"
            className="inline-flex rounded-lg border border-[#1a2a31] bg-[#091115]/90 p-0.5"
          >
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'days'}
              onClick={() => setTab('days')}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                tab === 'days' ? 'bg-[#113834] text-[#9bf0e4]' : 'text-muted hover:text-ink'
              }`}
            >
              По дням
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'balance'}
              onClick={() => setTab('balance')}
              className={`rounded-md px-2.5 py-1 text-xs font-medium transition ${
                tab === 'balance' ? 'bg-[#113834] text-[#9bf0e4]' : 'text-muted hover:text-ink'
              }`}
            >
              Баланс и виды ТО
            </button>
          </div>
          {tab === 'days' && (
            <button
              type="button"
              onClick={() =>
                void exportSvgChartToPng(svgRef.current, {
                  filename: 'fixrate-plan-load.png',
                  title: 'Загрузка плана ТО по дням',
                  subtitle: `Сотрудников: ${workers.length || 1} · суточный лимит ${fmtDur(capacity)}`,
                  legend: [
                    { label: 'Норма', color: '#65D8CA' },
                    { label: 'Пик (>85%)', color: '#E5A94C' },
                    { label: 'Перегруз (>100%)', color: '#F43F5E' },
                  ],
                })
              }
              className="inline-flex items-center rounded-lg border border-[#253942] bg-[#091115]/90 px-2.5 py-1.5 text-xs font-medium text-ink-soft transition hover:border-accent/50 hover:text-ink"
            >
              Скачать PNG
            </button>
          )}
        </div>
      </div>

      {tab === 'days' ? (
        <div className="space-y-2.5">
          <div className="w-full overflow-x-auto">
            <svg
              ref={svgRef}
              viewBox={`0 0 ${W} ${H}`}
              className="h-auto w-full min-w-[560px] select-none"
              role="img"
              aria-label="Столбчатый график загрузки смен по дням"
            >
              <defs>
                <linearGradient id={`${uid}-teal`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#5eead4" stopOpacity="0.95" />
                  <stop offset="100%" stopColor="#14b8a6" stopOpacity="0.35" />
                </linearGradient>
                <linearGradient id={`${uid}-amber`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#fcd34d" stopOpacity="0.95" />
                  <stop offset="100%" stopColor="#f59e0b" stopOpacity="0.35" />
                </linearGradient>
                <linearGradient id={`${uid}-rose`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#fda4af" stopOpacity="0.95" />
                  <stop offset="100%" stopColor="#f43f5e" stopOpacity="0.4" />
                </linearGradient>
              </defs>

              {yTicks.map((tick) => {
                const y = yForHours(tick);
                return (
                  <g key={tick}>
                    <line
                      x1={padL}
                      x2={W - padR}
                      y1={y}
                      y2={y}
                      stroke="rgba(255,255,255,0.05)"
                      strokeWidth="1"
                    />
                    <text
                      x={padL - 8}
                      y={y + 3.5}
                      textAnchor="end"
                      fill="rgba(255,255,255,0.35)"
                      fontSize="10"
                      fontFamily="var(--font-mono, monospace)"
                    >
                      {tick}ч
                    </text>
                  </g>
                );
              })}

              <line
                x1={padL}
                x2={W - padR}
                y1={limitY}
                y2={limitY}
                stroke="rgba(251,191,36,0.45)"
                strokeWidth="1"
                strokeDasharray="4 4"
              />
              <text
                x={W - padR}
                y={Math.max(10, limitY - 5)}
                textAnchor="end"
                fill="rgba(251,191,36,0.75)"
                fontSize="10"
                fontFamily="var(--font-mono, monospace)"
              >
                лимит {fmtNum(capHours)} ч
              </text>

              {days.map((d, idx) => {
                const mins = loads[idx] ?? 0;
                const hours = mins / 60;
                const x = padL + idx * step + (step - barW) / 2;
                const y = yForHours(hours);
                const h = Math.max(2, padT + innerH - y);
                const isSelected = idx + 1 === selectedDay;
                const isHovered = idx === hoveredIdx;
                const grad =
                  mins > capacity
                    ? `url(#${uid}-rose)`
                    : mins >= capacity * 0.85
                      ? `url(#${uid}-amber)`
                      : `url(#${uid}-teal)`;
                const dimOthers = hoveredIdx !== null && !isHovered && !isSelected;
                return (
                  <g
                    key={d.date}
                    className="cursor-pointer"
                    onMouseEnter={() => setHoveredIdx(idx)}
                    onMouseLeave={() => setHoveredIdx(null)}
                    onClick={() => onSelectDay(idx + 1)}
                  >
                    <rect
                      x={padL + idx * step}
                      y={padT}
                      width={step}
                      height={innerH + padB}
                      fill="transparent"
                    />
                    {isSelected && (
                      <rect
                        x={x - 4}
                        y={padT}
                        width={barW + 8}
                        height={innerH}
                        rx="6"
                        fill="rgba(45,212,191,0.07)"
                      />
                    )}
                    <rect
                      x={x}
                      y={y}
                      width={barW}
                      height={h}
                      rx={barW / 2}
                      fill={grad}
                      opacity={dimOthers ? 0.42 : 1}
                      style={{ transition: 'opacity 180ms ease' }}
                    />
                    {isSelected && (
                      <circle
                        cx={x + barW / 2}
                        cy={y}
                        r="2.5"
                        fill="#ffffff"
                      />
                    )}
                    <text
                      x={x + barW / 2}
                      y={H - 6}
                      textAnchor="middle"
                      fill={isSelected ? '#5eead4' : isHovered ? 'rgba(255,255,255,0.85)' : 'rgba(255,255,255,0.38)'}
                      fontWeight={isSelected ? 700 : 400}
                      fontSize="10"
                      fontFamily="var(--font-mono, monospace)"
                    >
                      {idx + 1}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted/80">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-[#2dd4bf]" /> Норма
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-[#f59e0b]" /> 85–100%
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-[#fb7185]" /> Перегрузка
              </span>
            </div>
            <span>Клик по дню открывает список нарядов смены выше</span>
          </div>
        </div>
      ) : (
        <div className="grid gap-6 pt-1 md:grid-cols-2">
          <div className="space-y-3">
            <h5 className="text-xs font-medium uppercase tracking-wider text-muted">Исполнители</h5>
            <div className="space-y-3">
              {workerStats.map((w) => (
                <div key={w.worker} className="space-y-1.5">
                  <div className="flex items-baseline justify-between gap-2 text-xs">
                    <span className="font-medium text-ink">{w.label}</span>
                    <span className="text-muted tabular-nums">
                      <strong className="font-medium text-ink-soft">{fmtNum(w.hours)} ч</strong> · {w.orders} нарядов · {Math.round(w.pct)}%
                    </span>
                  </div>
                  <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${
                        w.pct > 100 ? 'bg-rose-400' : w.pct >= 85 ? 'bg-amber-400' : 'bg-accent'
                      }`}
                      style={{ width: `${Math.min(100, w.pct)}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="space-y-3">
            <h5 className="text-xs font-medium uppercase tracking-wider text-muted">Виды ТО</h5>
            {kindStats.length ? (
              <div className="space-y-3">
                {kindStats.map((k) => (
                  <div key={k.kind} className="space-y-1.5">
                    <div className="flex items-baseline justify-between gap-2 text-xs">
                      <span className="font-medium text-ink">{k.kind}</span>
                      <span className="text-muted tabular-nums">
                        <strong className="font-medium text-ink-soft">{fmtNum(k.hours)} ч</strong> · {k.orders} нарядов · {Math.round(k.share)}%
                      </span>
                    </div>
                    <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.06]">
                      <div
                        className="h-full rounded-full bg-accent/80 transition-all duration-300"
                        style={{ width: `${Math.min(100, k.share)}%` }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted">Нет данных по видам ТО.</p>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

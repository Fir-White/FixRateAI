import { useMemo, useState } from 'react';
import { Button } from '@/shared/ui/Button';
import type { Calendar } from './SourceCalendar';
import type { ExcelAutoFixRequest } from './AnalysisExcelEditor';

export type RecJob = {
  id: string;
  day: number;
  start: string;
  end: string;
  offset: number;
  duration: number;
  worker: number;
  locked: boolean;
  title: string;
  kind: string;
  minutes: number;
  row: number;
  window: number[];
  period: string;
  points?: number[];
};

type Recommendation =
  | {
      id: string;
      severity: 'overload' | 'peak';
      kind: 'move';
      fromDay: number;
      toDay: number;
      outsideWindow: boolean;
      jobId: string;
      jobTitle: string;
      row: number;
      duration: number;
      time: string;
      fromPct: number;
      afterFromPct: number;
      afterToPct: number;
      toFreeBefore: number;
    }
  | {
      id: string;
      severity: 'overload' | 'peak';
      kind: 'norm';
      day: number;
      pct: number;
      afterPct: number;
      row: number;
      partRows: number[];
      jobTitle: string;
      duration: number;
      targetMin: number;
      window: number[];
    }
  | {
      id: string;
      severity: 'overload';
      kind: 'configure';
      maxLoadMin: number;
      currentCapacity: number;
      suggestedToSharePct: number;
      suggestedShiftHours: number;
      overloadedCount: number;
    };

type Props = {
  source: Calendar;
  loads: number[];
  jobs: RecJob[];
  revision: number;
  draft: boolean;
  canRevise: boolean;
  canConfigure: boolean;
  assigned: boolean;
  busy: boolean;
  onSelectDay: (day: number) => void;
  onApplyMove: (jobId: string, targetDay: number, time: string) => void;
  onOpenExcelRow: (row: number, hint: string) => void;
  onOpenExcelAutoFix: (req: ExcelAutoFixRequest) => void;
  onStartRevise: () => void;
  onApplyConfigure: (params: { shift_hours: number; to_share: number }) => void;
};

const fmtDur = (minutes: number) => {
  const total = Math.round(minutes);
  if (total < 60) return `${total} мин`;
  const h = Math.floor(total / 60);
  const rem = total % 60;
  return rem ? `${h} ч ${rem} мин` : `${h} ч`;
};

const clock = (offset: number) =>
  `${String(Math.floor(((offset + 480) % 1440) / 60)).padStart(2, '0')}:${String(offset % 60).padStart(2, '0')}`;

const periodBounds = (period: string): [number, number] => {
  if (period === 'день') return [0, 720];
  if (period === 'ночь') return [720, 1440];
  return [0, 1440];
};

function findFreeOffset(dayJobs: RecJob[], duration: number, period: string): number | null {
  const [lo, hi] = periodBounds(period);
  if (duration > hi - lo) return null;
  const intervals = dayJobs
    .map((j) => [j.offset, j.offset + j.duration] as [number, number])
    .sort((a, b) => a[0] - b[0]);
  let cursor = lo;
  for (const [start, end] of intervals) {
    if (end <= cursor) continue;
    if (start >= cursor + duration) return cursor;
    cursor = Math.max(cursor, end);
    if (cursor + duration > hi) return null;
  }
  return cursor + duration <= hi ? cursor : null;
}

function pointDayBounds(job: RecJob, allJobs: RecJob[], totalDays: number): [number, number] {
  if (!job.points || job.points.length === 0) return [1, totalDays];
  const myFirst = job.points[0];
  let minDay = 1;
  let maxDay = totalDays;
  for (const other of allJobs) {
    if (other.id === job.id || other.row !== job.row || !other.points || other.points.length === 0) continue;
    if (other.points[0] < myFirst) minDay = Math.max(minDay, other.day + 1);
    else if (other.points[0] > myFirst) maxDay = Math.min(maxDay, other.day - 1);
  }
  return [minDay, maxDay];
}

export function PlanRecommendations({
  source,
  loads,
  jobs,
  revision,
  draft,
  canRevise,
  canConfigure,
  assigned,
  busy,
  onSelectDay,
  onOpenExcelRow,
  onOpenExcelAutoFix,
  onApplyConfigure,
}: Props) {
  const [expanded, setExpanded] = useState(false);

  const recommendations = useMemo<Recommendation[]>(() => {
    const cap = source.capacity;
    if (!cap || !loads.length) return [];

    const jobsByDay = new Map<number, RecJob[]>();
    for (const j of jobs) {
      const list = jobsByDay.get(j.day) ?? [];
      list.push(j);
      jobsByDay.set(j.day, list);
    }

    const problemDays = loads
      .map((load, idx) => ({ day: idx + 1, load, pct: Math.round((load / cap) * 100) }))
      .filter((d) => d.load > cap * 0.85)
      .sort((a, b) => b.load - a.load);

    if (!problemDays.length) return [];

    const result: Recommendation[] = [];
    const usedRows = new Set<number>();

    const underloadedDays = loads
      .map((load, idx) => ({ day: idx + 1, load, free: Math.max(0, cap - load) }))
      .filter((d) => d.load < cap * 0.78);

    const findNearestFree = (day: number) => {
      let best: { day: number; free: number } | null = null;
      let bestDist = Infinity;
      for (const cand of underloadedDays) {
        const dist = Math.abs(cand.day - day);
        if (dist === 0) continue;
        if (dist < bestDist || (dist === bestDist && cand.free > (best?.free ?? 0))) {
          best = { day: cand.day, free: cand.free };
          bestDist = dist;
        }
      }
      return best;
    };

    for (const pd of problemDays) {
      const severity: 'overload' | 'peak' = pd.load > cap ? 'overload' : 'peak';

      if (revision > 0) {
        const dayJobs = (jobsByDay.get(pd.day) ?? [])
          .filter((j) => j.period === 'окно' && !usedRows.has(j.row))
          .sort((a, b) => Number(a.locked) - Number(b.locked) || b.duration - a.duration);

        let moved = false;
        const pickBestTarget = (job: RecJob, minD: number, maxD: number) => {
          let best: { day: number; offset: number; load: number } | null = null;
          for (let d = minD; d <= maxD; d++) {
            if (d === pd.day || d < 1 || d > loads.length) continue;
            const targetLoad = loads[d - 1];
            if (targetLoad + job.duration > cap) continue;
            if (targetLoad + job.duration >= pd.load - 15) continue;
            const freeOffset = findFreeOffset(jobsByDay.get(d) ?? [], job.duration, job.period);
            if (freeOffset === null) continue;
            if (
              !best ||
              targetLoad < best.load ||
              (targetLoad === best.load && Math.abs(d - pd.day) < Math.abs(best.day - pd.day))
            ) {
              best = { day: d, offset: freeOffset, load: targetLoad };
            }
          }
          return best;
        };

        for (const job of dayJobs) {
          const [ptMin, ptMax] = pointDayBounds(job, jobs, loads.length);
          const inWinMin = Math.max(job.window[0], ptMin);
          const inWinMax = Math.min(job.window[job.window.length - 1], ptMax);
          let bestTarget = inWinMin <= inWinMax ? pickBestTarget(job, inWinMin, inWinMax) : null;
          let outsideWindow = false;
          if (!bestTarget && ptMin <= ptMax) {
            bestTarget = pickBestTarget(job, ptMin, ptMax);
            outsideWindow = !!bestTarget;
          }
          if (bestTarget) {
            usedRows.add(job.row);
            result.push({
              id: `move:${job.id}:${bestTarget.day}`,
              severity,
              kind: 'move',
              fromDay: pd.day,
              toDay: bestTarget.day,
              outsideWindow,
              jobId: job.id,
              jobTitle: job.title,
              row: job.row,
              duration: job.duration,
              time: clock(bestTarget.offset),
              fromPct: pd.pct,
              afterFromPct: Math.round(((pd.load - job.duration) / cap) * 100),
              afterToPct: Math.round(((bestTarget.load + job.duration) / cap) * 100),
              toFreeBefore: Math.max(0, cap - bestTarget.load),
            });
            moved = true;
            break;
          }
        }

        if (!moved) {
          const heavy = (jobsByDay.get(pd.day) ?? [])
            .filter((j) => j.period === 'окно' && !usedRows.has(j.row) && j.duration >= 45)
            .sort((a, b) => b.duration - a.duration)[0];
          if (heavy) {
            usedRows.add(heavy.row);
            const task = source.tasks.find((t) => t.row === heavy.row);
            const partRows =
              heavy.points && heavy.points.length
                ? heavy.points
                : (task?.parts ?? []).filter((p) => p.hours).map((p) => p.row);
            const baseOther = Math.max(0, pd.load - heavy.duration);
            const targetLoad = Math.floor(cap * 0.8);
            const targetMin = Math.max(30, Math.min(heavy.duration - 20, targetLoad - baseOther));
            const afterPct = Math.round(((baseOther + targetMin) / cap) * 100);
            result.push({
              id: `norm:${pd.day}:${heavy.row}`,
              severity,
              kind: 'norm',
              day: pd.day,
              pct: pd.pct,
              afterPct,
              row: heavy.row,
              partRows: partRows.length ? partRows : [heavy.row],
              jobTitle: heavy.title,
              duration: heavy.duration,
              targetMin,
              window: heavy.window,
            });
          }
        }
      } else {
        const rawJobs = (source.days[pd.day - 1]?.jobs ?? [])
          .filter((j) => j.period === 'окно' && !usedRows.has(j.row))
          .sort((a, b) => b.minutes - a.minutes);
        const heavy = rawJobs[0];
        if (heavy) {
          usedRows.add(heavy.row);
          const task = source.tasks.find((t) => t.row === heavy.row);
          const partRows =
            heavy.points && heavy.points.length
              ? heavy.points
              : (task?.parts ?? []).filter((p) => p.hours).map((p) => p.row);
          const baseOther = Math.max(0, pd.load - heavy.minutes);
          const targetLoad = Math.floor(cap * 0.8);
          const targetMin = Math.max(30, Math.min(heavy.minutes - 20, targetLoad - baseOther));
          const afterPct = Math.round(((baseOther + targetMin) / cap) * 100);
          result.push({
            id: `norm-raw:${pd.day}:${heavy.row}`,
            severity,
            kind: 'norm',
            day: pd.day,
            pct: pd.pct,
            afterPct,
            row: heavy.row,
            partRows: partRows.length ? partRows : [heavy.row],
            jobTitle: task?.title ?? `Строка ${heavy.row}`,
            duration: heavy.minutes,
            targetMin,
            window: heavy.window,
          });
        }
      }
    }

    const overloaded = problemDays.filter((d) => d.load > cap);
    if (overloaded.length > 0 && canConfigure && source.scenario) {
      const maxLoadMin = overloaded[0].load;
      const curShiftH = Number(source.scenario.shift_hours) || 22;
      const neededShare = Math.min(1, maxLoadMin / (curShiftH * 60));
      const suggestedToSharePct = Math.min(100, Math.ceil(neededShare * 100));
      const suggestedShiftHours =
        neededShare <= 0.95 ? curShiftH : Math.min(24, Math.ceil((maxLoadMin / 60 / 0.85) * 2) / 2);
      result.push({
        id: 'configure:capacity',
        severity: 'overload',
        kind: 'configure',
        maxLoadMin,
        currentCapacity: cap,
        suggestedToSharePct,
        suggestedShiftHours,
        overloadedCount: overloaded.length,
      });
    }

    return result;
  }, [source, loads, jobs, revision, canConfigure]);

  const overloadedCount = loads.filter((l) => l > source.capacity).length;
  const peakCount = loads.filter((l) => l > source.capacity * 0.85 && l <= source.capacity).length;

  if (!recommendations.length) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-emerald-400/25 bg-emerald-500/[0.06] px-5 py-3.5 text-sm">
        <div className="flex items-center gap-2.5">
          <span className="h-2.5 w-2.5 shrink-0 rounded-full bg-emerald-400" aria-hidden="true" />
          <p className="font-medium text-ink">
            Распределение сбалансировано — перегруженных и пиковых смен (&gt;85%) нет.
          </p>
        </div>
      </div>
    );
  }

  return (
    <section
      aria-label="Предложения по улучшению"
      className="rounded-2xl border border-line/70 bg-surface"
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full flex-wrap items-center justify-between gap-3 px-5 py-3.5 text-left transition duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] hover:bg-white/[0.02]"
      >
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <h4 className="text-base font-semibold tracking-tight text-ink">
              Предложения по улучшению
            </h4>
            <span
              className={`rounded-full border px-2 py-0.5 text-xs font-semibold tabular-nums ${
                overloadedCount > 0
                  ? 'border-rose-400/30 bg-rose-400/15 text-rose-200'
                  : 'border-amber-400/30 bg-amber-400/15 text-amber-200'
              }`}
            >
              {recommendations.length}
            </span>
          </div>
          <p className="text-xs text-muted">
            {overloadedCount > 0
              ? `Найдено ${overloadedCount} смен с перегрузкой (>100%) и ${peakCount} пиковых (>85%).`
              : `Перегрузки выше лимита нет, но ${peakCount} смен загружены более чем на 85%.`}
          </p>
        </div>
        <span
          aria-hidden="true"
          className={`inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-line bg-canvas-soft text-accent transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] ${
            expanded ? 'rotate-180' : ''
          }`}
        >
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
            <path
              d="M4 6l4 4 4-4"
              stroke="currentColor"
              strokeWidth="1.75"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </span>
      </button>

      {expanded && (
        <div className="grid gap-3 border-t border-line/60 p-5 md:grid-cols-2">
        {recommendations.map((rec) => {
          const isOverload = rec.severity === 'overload';
          const badgeCls = isOverload
            ? 'bg-rose-400/15 text-rose-200 border-rose-400/30'
            : 'bg-amber-400/15 text-amber-200 border-amber-400/30';

          if (rec.kind === 'move') {
            const excelHint = `Смена ${rec.fromDay} загружена на ${rec.fromPct}%. Можно перенести работу «${rec.jobTitle}» (${fmtDur(rec.duration)}) на смену ${rec.toDay}.`;
            return (
              <div
                key={rec.id}
                className="flex flex-col justify-between gap-3 rounded-xl border border-line/70 bg-canvas-soft/70 p-4"
              >
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className={`rounded-md border px-2 py-0.5 font-semibold ${badgeCls}`}>
                      {isOverload ? 'Перегрузка' : `Пик ${rec.fromPct}%`} · смена {rec.fromDay}
                    </span>
                    <span className="text-muted">
                      {rec.outsideWindow ? 'Сдвиг на свободную смену' : 'Перенос внутри окна'}
                    </span>
                  </div>
                  <p className="text-sm font-medium text-ink">{rec.jobTitle}</p>
                  <p className="text-xs leading-relaxed text-muted">
                    Перенести <strong className="text-ink-soft">{fmtDur(rec.duration)}</strong> со смены{' '}
                    <button
                      type="button"
                      className="font-semibold text-accent hover:underline"
                      onClick={() => onSelectDay(rec.fromDay)}
                    >
                      №{rec.fromDay}
                    </button>{' '}
                    на смену{' '}
                    <button
                      type="button"
                      className="font-semibold text-accent hover:underline"
                      onClick={() => onSelectDay(rec.toDay)}
                    >
                      №{rec.toDay}
                    </button>{' '}
                    (свободно {fmtDur(rec.toFreeBefore)}). Загрузка смены №{rec.fromDay} снизится с{' '}
                    <span className="tabular-nums text-ink-soft">{rec.fromPct}%</span> до{' '}
                    <span className="tabular-nums text-emerald-300">{rec.afterFromPct}%</span>.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={() =>
                      onOpenExcelAutoFix({
                        mode: 'move',
                        row: rec.row,
                        fromDay: rec.fromDay,
                        toDay: rec.toDay,
                        title: rec.jobTitle,
                        fromPct: rec.fromPct,
                        afterPct: rec.afterFromPct,
                      })
                    }
                  >
                    Исправить в Excel
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => onSelectDay(rec.fromDay)}
                  >
                    Открыть смену {rec.fromDay}
                  </Button>
                </div>
              </div>
            );
          }

          if (rec.kind === 'norm') {
            return (
              <div
                key={rec.id}
                className="flex flex-col justify-between gap-3 rounded-xl border border-line/70 bg-canvas-soft/70 p-4"
              >
                <div className="space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span className={`rounded-md border px-2 py-0.5 font-semibold ${badgeCls}`}>
                      {isOverload ? 'Перегрузка' : `Пик ${rec.pct}%`} · смена {rec.day}
                    </span>
                    <span className="text-muted">
                      Норма времени в Excel · строка {rec.row}
                    </span>
                  </div>
                  <p className="text-sm font-medium text-ink">{rec.jobTitle}</p>
                  <p className="text-xs leading-relaxed text-muted">
                    Перенос даты не снизит пик: с учётом ежедневных обходов этот комплекс на{' '}
                    <strong className="text-ink-soft">{fmtDur(rec.duration)}</strong> даст {rec.pct}% в
                    любой день. Снизить норму в столбце «Время на опер. Ч» до{' '}
                    <strong className="text-ink-soft">{fmtDur(rec.targetMin)}</strong> — загрузка смены
                    упадёт с <span className="tabular-nums text-ink-soft">{rec.pct}%</span> до{' '}
                    <span className="tabular-nums text-emerald-300">~{rec.afterPct}%</span>.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <Button
                    size="sm"
                    disabled={busy}
                    onClick={() =>
                      onOpenExcelAutoFix({
                        mode: 'norm',
                        row: rec.row,
                        day: rec.day,
                        partRows: rec.partRows,
                        currentMin: rec.duration,
                        targetMin: rec.targetMin,
                        title: rec.jobTitle,
                        fromPct: rec.pct,
                        afterPct: rec.afterPct,
                      })
                    }
                  >
                    Исправить в Excel
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => onSelectDay(rec.day)}
                  >
                    Открыть смену {rec.day}
                  </Button>
                </div>
              </div>
            );
          }

          return (
            <div
              key={rec.id}
              className="flex flex-col justify-between gap-3 rounded-xl border border-rose-400/30 bg-rose-500/[0.06] p-4"
            >
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className={`rounded-md border px-2 py-0.5 font-semibold ${badgeCls}`}>
                    Дефицит фонда · {rec.overloadedCount} смен
                  </span>
                  <span className="text-muted">Параметры сценария</span>
                </div>
                <p className="text-sm font-medium text-ink">
                  Пик {fmtDur(rec.maxLoadMin)} превышает лимит смены ({fmtDur(rec.currentCapacity)})
                </p>
                <p className="text-xs leading-relaxed text-muted">
                  Чтобы вместить все работы без сокращения объёма, можно временно увеличить долю ТО до{' '}
                  <strong className="text-ink-soft">{rec.suggestedToSharePct}%</strong> (фонд смены{' '}
                  {rec.suggestedShiftHours} ч) и пересчитать план.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2 pt-1">
                <Button
                  size="sm"
                  disabled={busy}
                  onClick={() =>
                    onApplyConfigure({
                      shift_hours: rec.suggestedShiftHours,
                      to_share: Math.min(1, rec.suggestedToSharePct / 100),
                    })
                  }
                >
                  Применить и пересчитать
                </Button>
              </div>
            </div>
          );
        })}
        </div>
      )}
    </section>
  );
}

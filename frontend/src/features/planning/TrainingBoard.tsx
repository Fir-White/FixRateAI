import { useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { request } from '@/shared/api/request';
import { workbooks, type WorkbookSheetRow } from '@/shared/api/workbooks';
import { useSession } from '@/shared/session/SessionContext';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button, buttonClassName } from '@/shared/ui/Button';
import type { Calendar } from './SourceCalendar';
import { PlanLoadChart } from './PlanLoadChart';
import { PlanRecommendations } from './PlanRecommendations';
import { PreviousOrdersNotice, type PreviousOrdersSummary } from './PreviousOrdersNotice';
import { SiteLoadDayBreakdown, SiteLoadFooterRow, type SiteLoadSummary } from './SiteLoadFooterRow';
import type { ExcelAutoFixRequest } from './AnalysisExcelEditor';

type Job = {
  id: string;
  day: number;
  start: string;
  end: string;
  offset: number;
  duration: number;
  worker: number;
  locked: boolean;
  order?: string;
  title: string;
  kind: string;
  minutes: number;
  row: number;
  window: number[];
  period: string;
  points?: number[];
};
type Action = 'calculate' | 'configure' | 'move' | 'rebalance_move' | 'unlock' | 'approve' | 'release' | 'revise' | 'assign';
type Unplaced = {
  id?: string;
  row: number;
  title?: string;
  kind?: string;
  minutes?: number;
  duration?: number;
  period?: string;
  window?: number[];
  reason: string;
  reason_code?: string;
};
type Plan = {
  revision: number;
  replaced: boolean;
  stopped: boolean;
  state: 'empty' | 'draft' | 'approved' | 'released';
  jobs: Job[];
  loads: number[];
  workers?: number[];
  worker_loads?: number[][];
  worker_labels?: Record<string, string>;
  order_count: number;
  roster_key?: string;
  action?: Action;
  change?: { previous: string; current: string; row: number };
  history: { revision: number; action: Action }[];
  unplaced?: Unplaced[];
  previous_orders?: PreviousOrdersSummary;
  superseded_orders?: number;
  site_load?: SiteLoadSummary;
};
type WorkspaceTab = 'matrix' | 'resources' | 'works' | 'unplaced' | 'history' | 'basis';

const labels = { empty: 'Исходный график', draft: 'Черновик', approved: 'Согласован', released: 'Наряды созданы' };
const actions: Record<Action, string> = {
  calculate: 'Расчёт',
  configure: 'Параметры сценария',
  move: 'Перенос',
  rebalance_move: 'Выравнивание',
  unlock: 'Снято закрепление',
  approve: 'Согласование',
  release: 'Наряды созданы',
  revise: 'Новый черновик',
  assign: 'Выдано исполнителям',
};
const WEEKDAYS = ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];
const num = (n: number | null | undefined) =>
  (typeof n === 'number' && Number.isFinite(n) ? n : 0).toLocaleString('ru-RU', { maximumFractionDigits: 2 });
const hrs = (m: number | null | undefined) => {
  const safe = typeof m === 'number' && Number.isFinite(m) ? m : 0;
  const total = Math.round(safe);
  if (total < 60) return `${num(safe)} мин`;
  const h = Math.floor(total / 60),
    rem = total % 60;
  return rem ? `${h} ч ${rem} мин` : `${h} ч`;
};
const compactDur = (m: number) => {
  const total = Math.round(m);
  if (total < 60) return `${total}м`;
  const h = Math.floor(total / 60),
    rem = total % 60;
  return rem ? `${h}ч${rem}` : `${h}ч`;
};
const clock = (minute: number) => `${String(Math.floor(((minute + 480) % 1440) / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`;
const field = 'min-w-0 rounded-lg border border-line bg-canvas-soft px-3 py-2 text-sm text-ink transition hover:border-line-strong focus:border-accent';
const panel = 'min-w-0 rounded-2xl border border-line/80 bg-surface p-5';

function detectDayColumns(rows: WorkbookSheetRow[]): Record<number, string> {
  for (const r of rows.slice(0, 15)) {
    const map: Record<number, string> = {};
    for (const [col, raw] of Object.entries(r.values)) {
      const trimmed = (raw ?? '').trim();
      if (/^\d{1,2}$/.test(trimmed)) {
        const d = Number(trimmed);
        if (d >= 1 && d <= 31 && !map[d]) map[d] = col;
      }
    }
    if (Object.keys(map).length >= 20) return map;
  }
  return {};
}

export function TrainingBoard({
  source,
  path,
  works,
  bookId,
  bookVersion,
  onScenarioChanged,
  onSynced,
}: {
  source: Calendar;
  path: string;
  works?: React.ReactNode;
  bookId?: string | null;
  bookVersion?: number;
  onScenarioChanged?: () => void;
  onSynced?: (nextAnalysisId: string, newVersion: number, sheet: string, openPlan?: boolean) => void;
}) {
  const [params, setParams] = useSearchParams();
  const rev = Number(params.get('trainingVersion')) || 0;
  const [refresh, reload] = useState(0);
  const [selected, select] = useState(1);
  const query = useApiQuery(() => request<Plan>(path + (rev ? `?revision=${rev}` : '')), [path, rev, refresh]);
  const plan = query.data;
  if (!plan)
    return (
      <div role="status" className="rounded-xl border border-line bg-surface p-4 text-sm text-muted">
        {query.error || 'Открываем план…'}
        {query.error && (
          <Button
            className="ml-3"
            size="sm"
            onClick={() => {
              const next = new URLSearchParams(params);
              next.delete('trainingVersion');
              setParams(next);
              reload(n => n + 1);
            }}
          >
            Последняя версия
          </Button>
        )}
      </div>
    );
  return (
    <Board
      key={`${path}:${rev}:${plan.revision}`}
      source={source}
      path={path}
      plan={plan}
      works={works}
      selected={selected}
      select={select}
      reload={() => reload(n => n + 1)}
      bookId={bookId}
      bookVersion={bookVersion}
      onScenarioChanged={onScenarioChanged}
      onSynced={onSynced}
    />
  );
}

function Board({
  source,
  path,
  plan,
  works,
  reload,
  selected,
  select,
  bookId,
  bookVersion,
  onScenarioChanged,
  onSynced,
}: {
  source: Calendar;
  path: string;
  plan: Plan;
  works?: React.ReactNode;
  reload: () => void;
  selected: number;
  select: (n: number) => void;
  bookId?: string | null;
  bookVersion?: number;
  onScenarioChanged?: () => void;
  onSynced?: (nextAnalysisId: string, newVersion: number, sheet: string, openPlan?: boolean) => void;
}) {
  const [params, setParams] = useSearchParams();
  const [wsTab, setWsTab] = useState<WorkspaceTab>('matrix');
  const [selectedTaskRow, setSelectedTaskRow] = useState<number | null>(null);
  const [editor, edit] = useState<{ job: Job; day: number; time: string; worker: number } | null>(null);
  const [confirm, ask] = useState<Action | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, fail] = useState('');
  const [scenarioYear, setScenarioYear] = useState(() => String(source.scenario?.year ?? Number(source.month.slice(0, 4))));
  const [shiftHours, setShiftHours] = useState(() => source.scenario?.shift_hours ?? '22');
  const trainingSite=useSession().profile?.trainingSite;
  const initialShare=Number(source.scenario?.to_share??2/3);
  const initialPct=String(Number((initialShare*100).toFixed(4)));
  const [toSharePct,setToSharePct]=useState(initialPct);
  const key = useRef({ intent: '', id: '' });

  const [dismissedDiff, setDismissedDiff] = useState(false);
  const diffStorageKey = `fixrate:opt-diff:${path}`;

  function version(v: number) {
    const next = new URLSearchParams(params);
    if (v) next.set('trainingVersion', String(v));
    else next.delete('trainingVersion');
    setParams(next);
    ask(null);
    edit(null);
    fail('');
  }

  async function save(action: Action, extra: Record<string, unknown> = {}) {
    if (!plan || busy) return;
    const body = { action, expected_revision: plan.revision, roster_key: action === 'assign' ? plan.roster_key : undefined, ...extra };
    const intent = JSON.stringify(body);
    if (key.current.intent !== intent) key.current = { intent, id: crypto.randomUUID() };
    setBusy(true);
    fail('');
    try {
      const result = await request<{ revision: number }>(path, { method: 'POST', body: JSON.stringify({ ...body, request_id: key.current.id }) });
      if (action === 'calculate' && plan.revision > 0) {
        try {
          const prevJobs = plan.jobs.map(j => ({
            id: j.id,
            row: j.row,
            title: j.title,
            day: j.day,
            worker: j.worker,
            start: j.start,
          }));
          sessionStorage.setItem(
            diffStorageKey,
            JSON.stringify({
              prevRevision: plan.revision,
              targetRevision: result.revision,
              prevPeakPct: peakPct,
              prevUnplaced: plan.unplaced?.length ?? 0,
              prevJobs,
            }),
          );
        } catch {
          // ignore storage quota issues
        }
      }
      if ((action === 'move' || action === 'rebalance_move') && typeof extra.day === 'number') select(extra.day);
      else if (action === 'move' && editor) select(editor.day);
      if (action === 'configure' && onScenarioChanged) onScenarioChanged();
      version(result.revision);
      reload();
    } catch (e) {
      fail(e instanceof Error ? e.message : 'Не удалось сохранить. Повторите действие.');
    } finally {
      setBusy(false);
    }
  }

  async function approveAndIssue(opts: { replacePreviousOrders?: boolean } = {}) {
    if (!plan || busy) return;
    setBusy(true);
    fail('');
    let currentRev = plan.revision;
    try {
      const r1 = await request<{ revision: number }>(path, {
        method: 'POST',
        body: JSON.stringify({ action: 'approve', expected_revision: currentRev, request_id: crypto.randomUUID() }),
      });
      currentRev = r1.revision;
      const r2 = await request<{ revision: number; roster_key?: string | null }>(path, {
        method: 'POST',
        body: JSON.stringify({ action: 'release', expected_revision: currentRev, request_id: crypto.randomUUID() }),
      });
      currentRev = r2.revision;
      const prev = plan.previous_orders;
      const needsExplicitReplace = Boolean(prev && prev.count > 0);
      const blockedByPrevious = Boolean(prev && prev.blocking > 0);
      if (!blockedByPrevious && (!needsExplicitReplace || opts.replacePreviousOrders)) {
        let rosterKey = r2.roster_key ?? plan.roster_key ?? null;
        if (!rosterKey) {
          const refreshed = await request<{ plan?: Plan; roster_key?: string | null }>(`${path}?revision=${currentRev}`);
          rosterKey = refreshed.roster_key ?? refreshed.plan?.roster_key ?? null;
        }
        if (rosterKey) {
          const r3 = await request<{ revision: number }>(path, {
            method: 'POST',
            body: JSON.stringify({
              action: 'assign',
              expected_revision: currentRev,
              roster_key: rosterKey,
              ...(opts.replacePreviousOrders ? { replace_previous_orders: true } : {}),
              request_id: crypto.randomUUID(),
            }),
          });
          currentRev = r3.revision;
        }
      }
      version(currentRev);
      reload();
    } catch (e) {
      fail(e instanceof Error ? e.message : 'Не удалось утвердить и выдать наряды. Повторите действие.');
      if (currentRev !== plan.revision) {
        version(currentRev);
        reload();
      }
    } finally {
      setBusy(false);
    }
  }

  function openExcelRow(row: number, hint: string) {
    const next = new URLSearchParams(params);
    next.set('tab', 'excel');
    next.set('excelRow', String(row));
    next.set('excelNonce', crypto.randomUUID());
    next.delete('excelColumn');
    if (source.source) next.set('sheet', source.source);
    next.set('excelHint', hint);
    next.delete('excelFromDay');
    next.delete('excelToDay');
    setParams(next);
  }

  function openExcelAutoFix(req: ExcelAutoFixRequest) {
    const next = new URLSearchParams(params);
    next.set('tab', 'excel');
    next.set('excelMode', req.mode);
    next.set('excelRow', String(req.row));
    next.set('excelTitle', req.title);
    if (req.fromPct) next.set('excelFromPct', String(req.fromPct));
    else next.delete('excelFromPct');
    if (req.afterPct) next.set('excelAfterPct', String(req.afterPct));
    else next.delete('excelAfterPct');
    if (req.mode === 'move') {
      next.set('excelFromDay', String(req.fromDay));
      next.set('excelToDay', String(req.toDay));
      next.delete('excelPartRows');
      next.delete('excelTargetMin');
      next.delete('excelCurrentMin');
    } else {
      next.set('excelFromDay', String(req.day));
      next.delete('excelToDay');
      next.set('excelPartRows', req.partRows.join(','));
      next.set('excelTargetMin', String(req.targetMin));
      next.set('excelCurrentMin', String(req.currentMin));
    }
    next.delete('excelHint');
    setParams(next);
  }

  const latest = plan.history[0]?.revision ?? 0;
  const historical = plan.revision !== latest;
  const readOnly = plan.replaced || plan.stopped || plan.action === 'assign';
  const draft = plan.state === 'draft' && !historical && !readOnly;
  const canConfigure = !!source.scenario?.unconfirmed && !historical && !readOnly && (plan.state === 'empty' || plan.state === 'draft');
  const day = source.days[selected - 1];
  const loads = plan.revision ? plan.loads : source.days.map(d => d.minutes);
  const dayJobs = plan.jobs.filter(j => j.day === selected);
  const filteredDayJobs = selectedTaskRow ? dayJobs.filter(j => j.row === selectedTaskRow) : dayJobs;
  const month = new Date(`${source.month}-01T12:00:00`);
  const dateName = month.toLocaleDateString('ru-RU', { month: 'long', year: 'numeric' });
  const tasks = useMemo(() => new Map(source.tasks.map(t => [t.row, t])), [source.tasks]);
  const discoveredSlots = (plan.workers?.length ? plan.workers : source.workers?.map(w => w.slot)) ??
    [...new Set([...plan.jobs.map(j => j.worker), ...(source.workers ?? []).map(w => w.slot)])].sort((a, b) => a - b);
  const workerSlots = [...new Set(discoveredSlots)].sort((a, b) => a - b);
  if (!workerSlots.length) workerSlots.push(1);
  const employeeLabels: Record<string, string> = {
    ...Object.fromEntries((source.workers ?? []).map(w => [String(w.slot), w.name])),
    ...(plan.worker_labels ?? {}),
  };
  const workerCount = Math.max(1, workerSlots.length || plan.workers?.length || source.worker_count || 1);
  const employeeName = (n: number) => employeeLabels[String(n)] || `Сотрудник ${n}`;
  const dailyCapacity = source.capacity * workerCount;
  const workerLoads = plan.worker_loads?.length ? plan.worker_loads :
    source.days.map((_d, index) => workerSlots.map(slot => plan.jobs.filter(j => j.day === index + 1 && j.worker === slot)
      .reduce((sum, j) => sum + (j.duration || j.minutes || 0), 0)));
  const total = loads.reduce((a, b) => a + b, 0);
  const peakMin = loads.length > 0 ? Math.max(...loads) : 0;
  const peakDayIndex = loads.length > 0 ? loads.indexOf(peakMin) : 0;
  const peakDayNum = peakDayIndex + 1;
  const peakPct = dailyCapacity > 0 && loads.length > 0 ? Math.round((peakMin / dailyCapacity) * 100) : 0;
  const highLoadDays = loads.filter(l => l > dailyCapacity * 0.85).length;
  const monthFundMin = dailyCapacity * Math.max(1, source.days.length);
  const monthUsedPct = monthFundMin > 0 ? Math.round((total / monthFundMin) * 100) : 0;
  const reservePerWorker = source.reserve ?? Math.max(0, 1320 - source.capacity);
  const shiftTotalPerWorker = source.capacity + reservePerWorker;

  const unplacedSuggestions = useMemo(() => {
    const list = plan.unplaced ?? [];
    if (!list.length || !source.days.length) return new Map<number, { fromDay: number; toDay: number; beforePct: number; afterPct: number }>();
    const simLoads = [...loads];
    const simWorkers = workerLoads.map(w => [...w]);
    const result = new Map<number, { fromDay: number; toDay: number; beforePct: number; afterPct: number }>();
    const totalDays = source.days.length;

    list.forEach((item, index) => {
      const fromDay = item.window?.[0];
      const dur = item.minutes ?? 0;
      if (!fromDay || dur <= 0 || dur > source.capacity) return;

      let bestDay: number | null = null;
      let bestScore = Number.POSITIVE_INFINITY;
      let bestWorkerIdx = -1;

      for (let d = 1; d <= totalDays; d++) {
        if (d === fromDay) continue;
        const dayTotal = simLoads[d - 1] ?? 0;
        if (dayTotal + dur > dailyCapacity) continue;
        const wLoads = simWorkers[d - 1] ?? [dayTotal];
        let chosenW = -1;
        let minW = Number.POSITIVE_INFINITY;
        for (let wi = 0; wi < wLoads.length; wi++) {
          if (wLoads[wi] + dur <= source.capacity && wLoads[wi] < minW) {
            minW = wLoads[wi];
            chosenW = wi;
          }
        }
        if (chosenW === -1) continue;
        const afterPct = dailyCapacity > 0 ? (dayTotal + dur) / dailyCapacity : 0;
        const dist = Math.abs(d - fromDay);
        // Prefer nearby days that stay comfortably under 85% load
        const score = dist * 2 + afterPct * 20 + (afterPct > 0.85 ? 50 : 0) + (d < fromDay ? 1 : 0);
        if (score < bestScore) {
          bestScore = score;
          bestDay = d;
          bestWorkerIdx = chosenW;
        }
      }

      if (bestDay !== null && bestWorkerIdx !== -1) {
        const beforeMin = simLoads[bestDay - 1] ?? 0;
        const beforePct = dailyCapacity > 0 ? Math.round((beforeMin / dailyCapacity) * 100) : 0;
        const afterPct = dailyCapacity > 0 ? Math.round(((beforeMin + dur) / dailyCapacity) * 100) : 0;
        simLoads[bestDay - 1] = beforeMin + dur;
        simWorkers[bestDay - 1][bestWorkerIdx] += dur;
        result.set(index, { fromDay, toDay: bestDay, beforePct, afterPct });
      }
    });
    return result;
  }, [plan.unplaced, source.days.length, source.capacity, loads, workerLoads, dailyCapacity]);

  // Build matrix lookup: (taskRow, dayNum) -> list of jobs/occurrences
  const matrixIndex = useMemo(() => {
    const map = new Map<string, { count: number; minutes: number; kinds: string[] }>();
    if (plan.revision && plan.jobs.length > 0) {
      for (const j of plan.jobs) {
        const k = `${j.row}:${j.day}`;
        const cur = map.get(k) ?? { count: 0, minutes: 0, kinds: [] };
        cur.count += 1;
        cur.minutes += j.duration || j.minutes;
        if (!cur.kinds.includes(j.kind)) cur.kinds.push(j.kind);
        map.set(k, cur);
      }
    } else {
      source.days.forEach((d, idx) => {
        const dayNum = idx + 1;
        for (const j of d.jobs) {
          const k = `${j.row}:${dayNum}`;
          const cur = map.get(k) ?? { count: 0, minutes: 0, kinds: [] };
          cur.count += 1;
          cur.minutes += j.minutes;
          map.set(k, cur);
        }
      });
    }
    return map;
  }, [plan.revision, plan.jobs, source.days]);

  type OptProposal =
    | { id: string; kind: 'include_clarified'; row: number; title: string; minutes: number; windowLabel: string }
    | { id: string; kind: 'move_unplaced'; row: number; title: string; fromDay: number; toDay: number; beforePct: number; afterPct: number }
    | { id: string; kind: 'smooth_peak'; jobId: string; row: number; title: string; minutes: number; fromDay: number; toDay: number; toWorker: number; fromPct: number; fromMin: number; toPctBefore: number; toPctAfter: number };

  const allOptProposals = useMemo<OptProposal[]>(() => {
    const out: OptProposal[] = [];

    // 1. Stale unplaced rows whose duration was missing or changed on "Проверка" since this plan snapshot
    const staleClarifiedRows = new Set<number>();
    for (const item of plan.unplaced ?? []) {
      const resolvedTask = tasks.get(item.row);
      const itemMin = typeof item.minutes === 'number' ? item.minutes : Number(item.minutes || 0);
      const taskMin = resolvedTask && typeof resolvedTask.minutes === 'number' ? resolvedTask.minutes : 0;
      const durationChanged = taskMin > 0 && (!(itemMin > 0) || Math.abs(itemMin - taskMin) >= 1);
      if (resolvedTask && durationChanged) {
        staleClarifiedRows.add(item.row);
        const w = item.window;
        const winLabel = w && w.length === 2 ? `окно ${w[0]}–${w[1]}` : 'по отметкам';
        out.push({
          id: `clar:${item.row}`,
          kind: 'include_clarified',
          row: item.row,
          title: item.title || resolvedTask.title || `Строка ${item.row}`,
          minutes: taskMin,
          windowLabel: winLabel,
        });
      }
    }

    // 2. Unplaced jobs that didn't fit in their day -> move to nearest free day
    (plan.unplaced ?? []).forEach((item, index) => {
      if (staleClarifiedRows.has(item.row)) return;
      const sug = unplacedSuggestions.get(index);
      if (sug) {
        out.push({
          id: `unp:${item.row}:${index}`,
          kind: 'move_unplaced',
          row: item.row,
          title: item.title || `Строка ${item.row}`,
          ...sug,
        });
      }
    });

    // 3. Peak-smoothing moves within allowed Excel windows (never breaking regulation windows)
    if (plan.revision > 0 && plan.jobs.length > 0 && loads.length > 1 && dailyCapacity > 0) {
      const simLoads = [...loads];
      const simWorkers = workerLoads.map(w => [...w]);
      const avgLoad = loads.reduce((a, b) => a + b, 0) / loads.length;
      const candidateDays = loads
        .map((m, i) => ({ day: i + 1, min: m }))
        .filter(d => d.min > avgLoad * 1.1 && d.min >= 120)
        .sort((a, b) => b.min - a.min)
        .slice(0, 5);

      const usedJobIds = new Set<string>();
      for (const peak of candidateDays) {
        if (out.length >= 12) break;
        const movable = plan.jobs
          .filter(j =>
            j.day === peak.day &&
            !j.locked &&
            !usedJobIds.has(j.id) &&
            j.window?.length === 2 &&
            j.window[0] < j.window[1] &&
            (j.duration || j.minutes) > 0,
          )
          .sort((a, b) => (b.duration || b.minutes) - (a.duration || a.minutes));

        for (const j of movable) {
          if (out.length >= 12) break;
          const dur = j.duration || j.minutes;
          const fromMin = simLoads[j.day - 1] ?? 0;
          const [wLeft, wRight] = j.window;
          let bestDay: number | null = null;
          let bestWorkerIdx = -1;
          let bestTargetLoad = Number.POSITIVE_INFINITY;

          for (let d = Math.max(1, wLeft); d <= Math.min(source.days.length, wRight); d++) {
            if (d === j.day) continue;
            const dayMin = simLoads[d - 1] ?? 0;
            // Only propose if moving genuinely lowers the peak by at least 20 min
            if (dayMin + dur >= fromMin - 20) continue;
            const wLoads = simWorkers[d - 1] ?? [dayMin];
            let chosenW = -1;
            let minW = Number.POSITIVE_INFINITY;
            for (let wi = 0; wi < wLoads.length; wi++) {
              if (wLoads[wi] + dur <= source.capacity && wLoads[wi] < minW) {
                minW = wLoads[wi];
                chosenW = wi;
              }
            }
            if (chosenW === -1) continue;
            if (dayMin < bestTargetLoad) {
              bestTargetLoad = dayMin;
              bestDay = d;
              bestWorkerIdx = chosenW;
            }
          }

          if (bestDay !== null && bestWorkerIdx !== -1) {
            const toMinBefore = simLoads[bestDay - 1] ?? 0;
            const fromPct = Math.round((fromMin / dailyCapacity) * 100);
            const toPctBefore = Math.round((toMinBefore / dailyCapacity) * 100);
            const toPctAfter = Math.round(((toMinBefore + dur) / dailyCapacity) * 100);
            const fromWIdx = Math.max(0, workerSlots.indexOf(j.worker));
            simLoads[j.day - 1] = Math.max(0, fromMin - dur);
            simLoads[bestDay - 1] = toMinBefore + dur;
            if (simWorkers[j.day - 1]?.[fromWIdx] !== undefined) {
              simWorkers[j.day - 1][fromWIdx] = Math.max(0, simWorkers[j.day - 1][fromWIdx] - dur);
            }
            simWorkers[bestDay - 1][bestWorkerIdx] += dur;
            usedJobIds.add(j.id);
            out.push({
              id: `smooth:${j.id}`,
              kind: 'smooth_peak',
              jobId: j.id,
              row: j.row,
              title: j.title || `Строка ${j.row}`,
              minutes: dur,
              fromDay: j.day,
              toDay: bestDay,
              toWorker: workerSlots[bestWorkerIdx] ?? 1,
              fromPct,
              fromMin,
              toPctBefore,
              toPctAfter,
            });
          }
        }
      }
    }

    return out;
  }, [plan.unplaced, plan.revision, plan.jobs, tasks, unplacedSuggestions, loads, workerLoads, dailyCapacity, source.days.length, source.capacity, workerSlots]);

  const staleClarifiedCount = useMemo(
    () => allOptProposals.filter(p => p.kind === 'include_clarified').length,
    [allOptProposals],
  );

  const [selectedOptIds, setSelectedOptIds] = useState<string[] | null>(null);
  const activeOptIds = useMemo(
    () => (selectedOptIds === null ? allOptProposals.map(p => p.id) : selectedOptIds.filter(id => allOptProposals.some(p => p.id === id))),
    [selectedOptIds, allOptProposals],
  );
  const toggleOptId = (id: string) => {
    setSelectedOptIds(prev => {
      const base = prev === null ? allOptProposals.map(p => p.id) : prev;
      return base.includes(id) ? base.filter(x => x !== id) : [...base, id];
    });
  };

  async function applySelectedProposals() {
    if (busy) return;
    const chosen = allOptProposals.filter(p => activeOptIds.includes(p.id));
    if (!chosen.length) return;

    const excelMoves = chosen.filter((p): p is Extract<OptProposal, { kind: 'move_unplaced' }> => p.kind === 'move_unplaced');
    const peakMoves = chosen.filter((p): p is Extract<OptProposal, { kind: 'smooth_peak' }> => p.kind === 'smooth_peak');
    const needsRecalc = chosen.some(p => p.kind === 'include_clarified');

    // Case A: Excel date moves (creates new workbook version + recalculates)
    if (excelMoves.length > 0 && bookId && bookVersion && onSynced) {
      await applySmartOptimize(excelMoves);
      return;
    }

    // Case B: Recalculate to include newly clarified rows (and optionally smooth peaks)
    if (needsRecalc) {
      ask(null);
      setSelectedOptIds(null);
      await save('calculate');
      return;
    }

    // Case C: In-window peak-smoothing moves -> update Excel vN+1 (for single-day marks) + move in plan
    if (peakMoves.length > 0) {
      setBusy(true);
      fail('');
      let currentRev = plan.revision;
      const appliedDiff: { row: number; title: string; from: string; to: string }[] = [];
      let syncedExcelVersion: number | null = null;

      // 1) Try to sync single-day mark moves into a new workbook version vN+1 (original v1 stays immutable!)
      if (bookId && bookVersion && onSynced) {
        try {
          const firstPage = await workbooks.cells(bookId, bookVersion, source.source, 0, '', true);
          const dayCols = detectDayColumns(firstPage.rows);
          const pageCache = new Map<number, WorkbookSheetRow[]>();
          pageCache.set(0, firstPage.rows);

          const loadRow = async (rowNum: number): Promise<WorkbookSheetRow | undefined> => {
            for (const rows of pageCache.values()) {
              const hit = rows.find(r => r.number === rowNum);
              if (hit) return hit;
            }
            if (firstPage.limit > 0) {
              for (let off = firstPage.limit; off < firstPage.total; off += firstPage.limit) {
                if (pageCache.has(off)) continue;
                const p = await workbooks.cells(bookId, bookVersion, firstPage.sheet, off, '', true);
                pageCache.set(off, p.rows);
                const hit = p.rows.find(r => r.number === rowNum);
                if (hit) return hit;
              }
            }
            return undefined;
          };

          const editsByRow = new Map<number, { row: number; values: Record<string, string>; registry_revision: string | null }>();
          for (const m of peakMoves) {
            const fromCol = dayCols[m.fromDay];
            const toCol = dayCols[m.toDay];
            if (!fromCol || !toCol) continue;
            const targetRow = await loadRow(m.row);
            if (!targetRow) continue;
            const fromVal = (targetRow.values[fromCol] ?? '').trim();
            const toVal = (targetRow.values[toCol] ?? '').trim();
            // Move mark in Excel when target day cell is empty (preserves contiguous multi-day window bands intact)
            if (fromVal && !toVal) {
              const existing = editsByRow.get(targetRow.number) ?? {
                row: targetRow.number,
                values: {},
                registry_revision: targetRow.registry_revision,
              };
              existing.values[fromCol] = '';
              existing.values[toCol] = fromVal;
              editsByRow.set(targetRow.number, existing);
            }
          }

          const edits = [...editsByRow.values()];
          if (edits.length > 0) {
            const saved = await workbooks.saveCells(
              bookId,
              bookVersion,
              {
                sheet: firstPage.sheet,
                request_id: crypto.randomUUID(),
                edits,
                added: [],
                reason: `Оптимизация графика: перенос ${edits.length} работ на менее загруженные дни`,
              },
              true,
            );
            const savedBook = saved.workbook;
            syncedExcelVersion = savedBook.version;
            const analysesBase = path.replace(/\/[^/]+\/training-plan$/, '');
            const nextRun = await request<{ analysis_id: string }>(`${analysesBase}/existing`, {
              method: 'POST',
              body: JSON.stringify({
                request_id: crypto.randomUUID(),
                book_id: savedBook.book_id,
                version: savedBook.version,
                source_sha256: savedBook.sha256,
                external_consent: false,
                include_analysis: true,
              }),
            });
            await request(`${analysesBase}/${encodeURIComponent(nextRun.analysis_id)}/training-plan`, {
              method: 'POST',
              body: JSON.stringify({
                action: 'calculate',
                expected_revision: 0,
                request_id: crypto.randomUUID(),
              }),
            });
            const nextPath = `${analysesBase}/${encodeURIComponent(nextRun.analysis_id)}/training-plan`;
            const presetMoved = peakMoves.map(m => ({
              row: m.row,
              title: m.title,
              from: `${m.fromDay} число (${m.fromPct}%)`,
              to: `${m.toDay} число (${m.toPctBefore}% → ${m.toPctAfter}% · Excel v${savedBook.version})`,
            }));
            try {
              sessionStorage.setItem(
                `fixrate:opt-diff:${nextPath}`,
                JSON.stringify({
                  prevRevision: plan.revision,
                  targetRevision: 1,
                  prevPeakPct: peakPct,
                  prevUnplaced: plan.unplaced?.length ?? 0,
                  prevJobs: [],
                  presetMoved,
                }),
              );
            } catch {
              // ignore
            }
            ask(null);
            setSelectedOptIds(null);
            onSynced(nextRun.analysis_id, savedBook.version, firstPage.sheet, true);
            setBusy(false);
            return;
          }
        } catch {
          // Fallback to in-plan move below if Excel cell sync wasn't applicable
        }
      }

      // 2) Apply in-window shift moves directly to the plan (preserves allowed Excel windows intact)
      const nextOffsetBySlot = new Map<string, number>();
      for (const j of plan.jobs) {
        const k = `${j.day}:${j.worker}`;
        const endOff = (j.offset ?? 0) + (j.duration || j.minutes || 0);
        if (endOff > (nextOffsetBySlot.get(k) ?? 0)) nextOffsetBySlot.set(k, endOff);
      }
      try {
        for (const m of peakMoves) {
          const slotKey = `${m.toDay}:${m.toWorker}`;
          const rawOff = nextOffsetBySlot.get(slotKey) ?? 0;
          const startOff = rawOff + m.minutes <= 1320 ? rawOff : 0;
          const timeStr = clock(startOff);
          const res = await request<{ revision: number }>(path, {
            method: 'POST',
            body: JSON.stringify({
              action: 'move',
              expected_revision: currentRev,
              job_id: m.jobId,
              day: m.toDay,
              time: timeStr,
              worker: m.toWorker,
              request_id: crypto.randomUUID(),
            }),
          });
          currentRev = res.revision;
          nextOffsetBySlot.set(slotKey, startOff + m.minutes);
          appliedDiff.push({
            row: m.row,
            title: m.title,
            from: `${m.fromDay} число (${m.fromPct}%)`,
            to: `${m.toDay} число · ${timeStr} (${m.toPctBefore}% → ${m.toPctAfter}% · ${employeeName(m.toWorker)}${syncedExcelVersion ? ` · Excel v${syncedExcelVersion}` : ''})`,
          });
        }
        try {
          sessionStorage.setItem(
            diffStorageKey,
            JSON.stringify({
              prevRevision: plan.revision,
              targetRevision: currentRev,
              prevPeakPct: peakPct,
              prevUnplaced: plan.unplaced?.length ?? 0,
              prevJobs: [],
              presetMoved: appliedDiff,
            }),
          );
        } catch {
          // ignore
        }
        ask(null);
        setSelectedOptIds(null);
        version(currentRev);
        reload();
      } catch (e) {
        fail(e instanceof Error ? e.message : 'Не удалось применить часть переносов.');
        if (currentRev !== plan.revision) {
          version(currentRev);
          reload();
        }
      } finally {
        setBusy(false);
      }
    }
  }

  async function applySmartOptimize(movesToApply: { row: number; title: string; fromDay: number; toDay: number; beforePct: number; afterPct: number }[]) {
    if (!movesToApply.length || !bookId || !bookVersion || !onSynced || busy) return;
    setBusy(true);
    fail('');
    try {
      const firstPage = await workbooks.cells(bookId, bookVersion, source.source, 0, '', true);
      const dayCols = detectDayColumns(firstPage.rows);
      const pageCache = new Map<number, WorkbookSheetRow[]>();
      pageCache.set(0, firstPage.rows);

      const loadRow = async (rowNum: number): Promise<WorkbookSheetRow | undefined> => {
        for (const rows of pageCache.values()) {
          const hit = rows.find(r => r.number === rowNum);
          if (hit) return hit;
        }
        if (firstPage.limit > 0) {
          for (let off = firstPage.limit; off < firstPage.total; off += firstPage.limit) {
            if (pageCache.has(off)) continue;
            const p = await workbooks.cells(bookId, bookVersion, firstPage.sheet, off, '', true);
            pageCache.set(off, p.rows);
            const hit = p.rows.find(r => r.number === rowNum);
            if (hit) return hit;
          }
        }
        return undefined;
      };

      const editsByRow = new Map<number, { row: number; values: Record<string, string>; registry_revision: string | null }>();
      const appliedMoves: { row: number; title: string; from: string; to: string }[] = [];

      for (const prop of movesToApply) {
        const fromCol = dayCols[prop.fromDay];
        const toCol = dayCols[prop.toDay];
        if (!fromCol || !toCol) continue;
        const targetRow = await loadRow(prop.row);
        if (!targetRow) continue;
        const existing = editsByRow.get(targetRow.number) ?? {
          row: targetRow.number,
          values: {},
          registry_revision: targetRow.registry_revision,
        };
        const fromVal = (existing.values[fromCol] ?? targetRow.values[fromCol] ?? '').trim();
        const fallbackMark =
          Object.values(dayCols)
            .map(c => (targetRow.values[c] ?? '').trim())
            .find(Boolean) || 'ТО';
        const mark = fromVal || fallbackMark;
        existing.values[fromCol] = '';
        existing.values[toCol] = mark;
        editsByRow.set(targetRow.number, existing);
        appliedMoves.push({
          row: prop.row,
          title: prop.title,
          from: `${prop.fromDay} число`,
          to: `${prop.toDay} число (загрузка: ${prop.beforePct}% → ${prop.afterPct}%)`,
        });
      }

      const edits = [...editsByRow.values()];
      if (!edits.length) {
        await save('calculate');
        return;
      }

      const saved = await workbooks.saveCells(
        bookId,
        bookVersion,
        {
          sheet: firstPage.sheet,
          request_id: crypto.randomUUID(),
          edits,
          added: [],
          reason: `Автооптимизация: перенос ${appliedMoves.length} неразмещённых работ на свободные дни`,
        },
        true,
      );
      const savedBook = saved.workbook;
      const analysesBase = path.replace(/\/[^/]+\/training-plan$/, '');
      const nextRun = await request<{ analysis_id: string }>(`${analysesBase}/existing`, {
        method: 'POST',
        body: JSON.stringify({
          request_id: crypto.randomUUID(),
          book_id: savedBook.book_id,
          version: savedBook.version,
          source_sha256: savedBook.sha256,
          external_consent: false,
          include_analysis: true,
        }),
      });
      await request(`${analysesBase}/${encodeURIComponent(nextRun.analysis_id)}/training-plan`, {
        method: 'POST',
        body: JSON.stringify({
          action: 'calculate',
          expected_revision: 0,
          request_id: crypto.randomUUID(),
        }),
      });
      const nextPath = `${analysesBase}/${encodeURIComponent(nextRun.analysis_id)}/training-plan`;
      try {
        sessionStorage.setItem(
          `fixrate:opt-diff:${nextPath}`,
          JSON.stringify({
            prevRevision: plan.revision,
            targetRevision: 1,
            prevPeakPct: peakPct,
            prevUnplaced: plan.unplaced?.length ?? 0,
            prevJobs: [],
            presetMoved: appliedMoves,
          }),
        );
      } catch {
        // ignore storage quota
      }
      ask(null);
      onSynced(nextRun.analysis_id, savedBook.version, firstPage.sheet, true);
    } catch (e) {
      fail(e instanceof Error ? e.message : 'Не удалось применить оптимизацию. Повторите действие.');
    } finally {
      setBusy(false);
    }
  }

  const optDiff = useMemo(() => {
    if (dismissedDiff || (plan.action !== 'calculate' && plan.action !== 'move')) return null;
    try {
      const raw = sessionStorage.getItem(diffStorageKey);
      if (!raw) return null;
      const snap = JSON.parse(raw) as {
        prevRevision: number;
        targetRevision: number;
        prevPeakPct: number;
        prevUnplaced: number;
        prevJobs: { id: string; row: number; title: string; day: number; worker: number; start: string }[];
        presetMoved?: { row: number; title: string; from: string; to: string }[];
      };
      if (snap.targetRevision !== plan.revision) return null;
      const moved: { row: number; title: string; from: string; to: string }[] = snap.presetMoved ? [...snap.presetMoved] : [];
      if (!moved.length && snap.prevJobs?.length) {
        const prevById = new Map(snap.prevJobs.map(j => [j.id, j]));
        for (const cur of plan.jobs) {
          const old = prevById.get(cur.id);
          if (!old) continue;
          if (old.day !== cur.day || old.worker !== cur.worker || old.start !== cur.start) {
            moved.push({
              row: cur.row,
              title: cur.title || `Строка ${cur.row}`,
              from: `${old.day} число · ${employeeName(old.worker)} (${old.start.slice(11, 16) || old.start})`,
              to: `${cur.day} число · ${employeeName(cur.worker)} (${cur.start.slice(11, 16) || cur.start})`,
            });
          }
        }
      }
      return {
        prevRevision: snap.prevRevision,
        currRevision: plan.revision,
        prevPeakPct: snap.prevPeakPct,
        currPeakPct: peakPct,
        prevUnplaced: snap.prevUnplaced,
        currUnplaced: plan.unplaced?.length ?? 0,
        moved,
      };
    } catch {
      return null;
    }
  }, [dismissedDiff, diffStorageKey, plan.action, plan.revision, plan.jobs, plan.unplaced?.length, peakPct, employeeLabels]);

  const prevOrders = plan.previous_orders;
  const hasPreviousOrders = Boolean(prevOrders && prevOrders.count > 0 && plan.action !== 'assign');
  const hasBlockingPrevious = Boolean(hasPreviousOrders && prevOrders && prevOrders.blocking > 0);
  const hasReplaceablePrevious = Boolean(hasPreviousOrders && prevOrders && prevOrders.replaceable > 0 && !hasBlockingPrevious);
  const prevVersionSuffix = prevOrders?.version ? ` (v${prevOrders.version})` : '';

  const next = plan.state === 'empty' ? 'calculate' : draft ? 'approve' : plan.state === 'approved' ? 'release' : plan.roster_key ? 'assign' : 'revise';
  const button: Record<Action, string> = {
    calculate: 'Сформировать план ТО',
    configure: 'Применить параметры',
    approve: hasBlockingPrevious
      ? 'Утвердить и сформировать наряды'
      : hasReplaceablePrevious
        ? 'Утвердить и заменить наряды'
        : 'Утвердить и выдать наряды',
    release: 'Сформировать наряды',
    revise: 'Новый черновик',
    assign: hasReplaceablePrevious ? 'Заменить и выдать задания' : 'Выдать задания исполнителям',
    move: '',
    rebalance_move: '',
    unlock: '',
  };
  const message: Record<Action, string> = {
    calculate: `Пересчитать распределение ${plan.jobs.length || source.count} работ между ${workerCount} сотрудниками в пределах окон из Excel (текущий пик: ${peakPct}%${plan.unplaced?.length ? `, неразмещённых: ${plan.unplaced.length}` : ''})? Ручные закрепления сохранятся, а после расчёта покажем список изменений.`,
    configure: '',
    approve: hasBlockingPrevious
      ? `Утвердить план (${plan.jobs.length} работ) и сформировать наряды без выдачи исполнителям? Выдача заблокирована, так как по предыдущей версии книги${prevVersionSuffix} уже начаты наряды (${prevOrders?.blocking}).`
      : hasReplaceablePrevious
        ? `Утвердить план (${plan.jobs.length} работ), отозвать ${prevOrders?.replaceable} прежних нарядов${prevVersionSuffix} и выдать новые задания исполнителям? История отменённых нарядов сохранится.`
        : `Утвердить план (${plan.jobs.length} работ) и сразу выдать наряды исполнителям? Задания появятся в разделе «Наряды» и в рабочем дне сотрудников.`,
    release: `Сформировать ${plan.jobs.length} нарядов по плану? Им будут присвоены номера без отправки исполнителям.`,
    assign: hasBlockingPrevious
      ? `Выдача заблокирована: по предыдущей версии книги${prevVersionSuffix} уже начаты или имеют отчёты ${prevOrders?.blocking} нарядов. Старые наряды не могут быть отменены автоматически.`
      : hasReplaceablePrevious
        ? `Отозвать ${prevOrders?.replaceable} прежних нарядов${prevVersionSuffix} и выдать ${plan.jobs.length} новых заданий исполнителям? История отменённых нарядов сохранится.`
        : `Выдать ${plan.jobs.length} заданий исполнителям объекта? Задания сразу появятся в разделе «Наряды» и в рабочем дне сотрудников.`,
    revise: 'Сохранить новый черновик на основе этой версии? Предыдущая версия останется в истории.',
    move: '',
    rebalance_move: '',
    unlock: '',
  };
  const needsRecalc = failure.includes('выполните расчёт заново') || failure.includes('уточнения изменились');
  const error = failure && (
    <div role="alert" className="flex flex-wrap items-center gap-2 rounded-lg border border-rose-400/35 bg-rose-500/10 px-3.5 py-2.5 text-sm text-rose-200">
      <span>{failure}</span>
      {needsRecalc && draft && (
        <Button size="sm" disabled={busy} onClick={() => void save('calculate')}>
          {busy ? 'Пересчитываем…' : 'Пересчитать план'}
        </Button>
      )}
      <Button
        size="sm"
        variant="ghost"
        onClick={() => {
          version(0);
          reload();
        }}
      >
        Обновить
      </Button>
    </div>
  );

  const selectedDayPct = dailyCapacity > 0 ? Math.round(((loads[selected - 1] ?? 0) / dailyCapacity) * 100) : 0;

  return (
    <section aria-label="План ТО" className="min-w-0 space-y-4">
      {/* Decluttered Stitch Screen 5 Top Control Bar */}
      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] px-5 py-4 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5 min-w-0">
            <h3 className="text-xl font-semibold tracking-tight text-ink first-letter:uppercase">{dateName}</h3>
            <span className="rounded-md bg-[#113834] px-2.5 py-0.5 text-xs font-medium text-[#9bf0e4]">
              {plan.action === 'assign' ? 'Задания выданы исполнителям' : labels[plan.state]}
              {plan.revision > 0 && ` · v${plan.revision}`}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {plan.revision > 0 && (
              <a className={buttonClassName('secondary')} href={`${path}/export.xlsx?revision=${plan.revision}`}
                title="Скачать Excel по дням: дата, сотрудник, работы и минуты">
                Скачать Excel по дням
              </a>
            )}
            <a
              className={buttonClassName('secondary')}
              href={`/api/v1/maintenance/work-orders/export-all.xlsx?month=${encodeURIComponent(source.month)}`}
              title="Скачать сводный Excel со всеми актуальными нарядами объекта за выбранный месяц"
            >
              Скачать все наряды
            </a>
            {plan.action === 'assign' && (
              <Link className={buttonClassName('primary')} to="/tasks">
                Наряды ({plan.order_count}) →
              </Link>
            )}
            {historical ? (
              <Button size="sm" onClick={() => version(0)}>
                К последней версии
              </Button>
            ) : (
              !readOnly && (
                <>
                  {draft && (
                    <Button size="sm" variant="secondary" disabled={busy || !!editor} onClick={() => ask('calculate')}>
                      Оптимизировать
                    </Button>
                  )}
                  {plan.state === 'approved' && (
                    <Button size="sm" variant="secondary" disabled={busy} onClick={() => ask('revise')}>
                      Исправить
                    </Button>
                  )}
                  {(trainingSite||next==='calculate'||next==='revise')&&<Button
                    size="sm"
                    disabled={busy || !!editor || (next==='approve' && !!plan.unplaced?.length) || (next==='assign' && hasBlockingPrevious)}
                    title={next==='assign' && hasBlockingPrevious ? 'Выдача заблокирована: есть начатые наряды предыдущей версии книги' : undefined}
                    onClick={() => (next === 'calculate' ? void save('calculate') : ask(next))}
                  >
                    {busy ? 'Сохраняем…' : button[next]}
                  </Button>}
                </>
              )
            )}
          </div>
        </div>

        <p className="text-sm text-muted">
          {trainingSite ? 'План обслуживания объекта' : 'Предварительный план по Excel'} · Сотрудников: {workerCount}
          {source.excluded.length > 0 ? ` · Вне расчёта: ${source.excluded.length}` : ''}
        </p>
        {!trainingSite&&<p className="text-xs text-muted">Расчёт использует условные смены. Для выпуска нарядов нужны подтверждённые смены и исполнители объекта.</p>}
        {plan.revision>0&&(plan.unplaced?.length
          ? <p className="text-sm text-muted">Размещено в сменах: <strong className="text-ink">{hrs(total)}</strong> из {hrs(source.minutes)} · не поместилось: {plan.unplaced.length} работ ({hrs(Math.max(0, source.minutes - total))}).</p>
          : Math.abs(source.minutes - total) >= 1 && <p className="text-xs text-muted">Округление до целых минут: {num(source.minutes)} → {num(total)} мин.</p>)}
        {!!plan.unplaced?.length&&<div role="status" className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-400/40 bg-amber-400/10 px-3.5 py-2.5 text-sm text-amber-100">
          <span>
            {staleClarifiedCount > 0 ? (
              <>
                Для <strong>{staleClarifiedCount}</strong> из {plan.unplaced.length} неразмещённых работ уже указана длительность на вкладке «Проверка». Обновите расчёт, чтобы включить их в смены.
              </>
            ) : (
              <>
                Не размещено работ: <strong>{plan.unplaced.length}</strong>. Согласование и выпуск недоступны до устранения дефицита.
              </>
            )}
          </span>
          <div className="flex flex-wrap items-center gap-2">
            {staleClarifiedCount > 0 && draft && (
              <Button size="sm" disabled={busy} onClick={() => void save('calculate')}>
                {busy ? 'Пересчитываем…' : 'Включить в расчёт →'}
              </Button>
            )}
            {wsTab !== 'unplaced' && (
              <Button size="sm" variant="secondary" onClick={() => setWsTab('unplaced')}>
                Показать неразмещённые →
              </Button>
            )}
          </div>
        </div>}
        <PreviousOrdersNotice previousOrders={plan.previous_orders} assigned={plan.action === 'assign'} />
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#1a2a31] pt-3">
          <div className="flex flex-wrap items-center gap-1" role="tablist" aria-label="Разделы планирования">
            {([
              ['matrix', 'Матрица'],
              ['resources', `Нагрузка${highLoadDays > 0 ? ` (${highLoadDays})` : ''}`],
              ...(plan.unplaced?.length ? [['unplaced', `Не размещено (${plan.unplaced.length})`] as const] : []),
              ['history', 'Версии'],
              ['basis', 'Параметры смены'],
            ] as const).map(([keyTab, label]) => (
              <button
                key={keyTab}
                type="button"
                role="tab"
                aria-selected={wsTab === keyTab}
                onClick={() => setWsTab(keyTab)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  wsTab === keyTab
                    ? 'bg-[#113834] text-[#9bf0e4]'
                    : 'text-muted hover:bg-[#142329] hover:text-ink'
                }`}
              >
                {label}
              </button>
            ))}
            <button
              type="button"
              onClick={() => {
                const nextP = new URLSearchParams(params);
                nextP.set('tab', 'excel');
                setParams(nextP);
              }}
              className="rounded-md px-3 py-1.5 text-xs font-medium text-muted transition hover:bg-[#142329] hover:text-ink"
            >
              Таблица Excel
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-3 text-xs text-muted tabular-nums">
            <span>
              <strong className="text-ink">{plan.order_count || source.count}</strong> работ
            </span>
            <span>·</span>
            <span>
              <strong className="text-ink">{num(total / 60)} ч</strong> ({Math.round(total)} мин)
            </span>
            <span>·</span>
            <span title={`Из ${dailyCapacity} мин планового ТО в день (${workerCount} сотр. × ${source.capacity} мин) в пиковый день (${peakDayNum} число) занято ${Math.round(peakMin)} мин`}>
              пик ({peakDayNum} чис.):{' '}
              <strong className={peakPct > 100 ? 'text-danger' : peakPct > 85 ? 'text-warning' : 'text-accent'}>
                {peakPct}%
              </strong>{' '}
              ({Math.round(peakMin)} из {dailyCapacity} мин ТО)
            </span>
          </div>
        </div>

        <details className="rounded-lg border border-[#1a2a31] bg-canvas-soft/40 px-3.5 py-2.5 text-xs text-ink-soft">
          <summary className="cursor-pointer font-medium text-muted hover:text-ink">
            Как посчитана нагрузка: 1 смена = {shiftTotalPerWorker} мин ({source.capacity} мин ТО + {reservePerWorker} мин резерв)
          </summary>
          <div className="mt-2.5 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-line/60 bg-surface/70 p-2.5">
              <p className="text-[11px] text-muted">Фонд 1 суточной смены</p>
              <p className="mt-0.5 font-medium text-ink">{shiftTotalPerWorker} мин ({num(shiftTotalPerWorker / 60)} ч)</p>
              <p className="mt-0.5 text-[11px] text-muted">{source.capacity} мин плановое ТО + {reservePerWorker} мин резерв</p>
            </div>
            <div className="rounded-lg border border-line/60 bg-surface/70 p-2.5">
              <p className="text-[11px] text-muted">Доступно в день ({workerCount} сотр.)</p>
              <p className="mt-0.5 font-medium text-ink">{dailyCapacity} мин ТО ({num(dailyCapacity / 60)} ч)</p>
              <p className="mt-0.5 text-[11px] text-muted">За месяц: {monthFundMin} мин ({monthUsedPct}% занято)</p>
            </div>
            <div className="rounded-lg border border-line/60 bg-surface/70 p-2.5">
              <p className="text-[11px] text-muted">Пиковый день ({peakDayNum} число)</p>
              <p className={`mt-0.5 font-medium ${peakPct > 100 ? 'text-rose-300' : peakPct > 85 ? 'text-amber-200' : 'text-accent'}`}>
                {Math.round(peakMin)} мин ({peakPct}% фонда ТО)
              </p>
              <p className="mt-0.5 text-[11px] text-muted">
                {peakMin > dailyCapacity
                  ? `Перегруз: +${Math.round(peakMin - dailyCapacity)} мин`
                  : `Свободно: ${Math.round(dailyCapacity - peakMin)} мин`}
              </p>
            </div>
            <div className="rounded-lg border border-line/60 bg-surface/70 p-2.5">
              <p className="text-[11px] text-muted">Статус размещения</p>
              <p className="mt-0.5 font-medium text-ink">
                {plan.unplaced?.length ? `Не размещено: ${plan.unplaced.length}` : 'Все работы размещены'}
              </p>
              <p className="mt-0.5 text-[11px] text-muted">
                {source.excluded.length > 0 ? (
                  <button
                    type="button"
                    className="text-accent underline"
                    onClick={() => {
                      const nextP = new URLSearchParams(params);
                      nextP.set('tab', 'review');
                      setParams(nextP);
                    }}
                  >
                    Вне расчёта: {source.excluded.length} → открыть «Проверка»
                  </button>
                ) : 'Пропусков по длительности нет'}
              </p>
            </div>
          </div>
        </details>
      </div>

      {plan.replaced && <p role="status" className="text-sm text-muted">Книга заменена. Сохранённый план доступен только для чтения.</p>}
      {plan.stopped && <p role="status" className="text-sm text-muted">Анализ остановлен. Сохранённый план доступен только для чтения.</p>}
      {confirm && !historical && !readOnly && (
        <div className={`${panel} space-y-4 border-accent/35`} role="group" aria-label="Подтверждение">
          {confirm === 'calculate' ? (
            <>
              <div className="space-y-1">
                <h4 className="text-base font-semibold text-ink">Предложения по оптимизации графика</h4>
                <p className="text-xs leading-relaxed text-muted">
                  Принцип оптимизации: 1) включаем работы с уточнённой длительностью, 2) переносим неразмещённые работы на ближайшие свободные дни, 3) сглаживаем пиковые дни, двигая работы только внутри допустимых окон из Excel (регламент не нарушается).
                </p>
              </div>

              {allOptProposals.length > 0 ? (
                <>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span className="text-ink-soft">
                      Найдено улучшений: <strong className="text-ink">{allOptProposals.length}</strong> · выбрано:{' '}
                      <strong className="text-accent">{activeOptIds.length}</strong>
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        className="text-accent hover:underline"
                        onClick={() => setSelectedOptIds(allOptProposals.map(p => p.id))}
                      >
                        Выбрать все
                      </button>
                      <span className="text-muted">·</span>
                      <button
                        type="button"
                        className="text-muted hover:text-ink hover:underline"
                        onClick={() => setSelectedOptIds([])}
                      >
                        Снять выбор
                      </button>
                    </div>
                  </div>

                  <ul className="max-h-72 space-y-2 overflow-auto rounded-xl border border-line/70 bg-canvas-soft/50 p-3 text-xs">
                    {allOptProposals.map(prop => {
                      const checked = activeOptIds.includes(prop.id);
                      return (
                        <li key={prop.id}>
                          <label className={`flex cursor-pointer items-start gap-2.5 rounded-lg border px-3 py-2.5 transition ${checked ? 'border-accent/40 bg-accent/[0.06]' : 'border-line/50 bg-surface/50 opacity-70'}`}>
                            <input
                              type="checkbox"
                              className="mt-0.5"
                              checked={checked}
                              disabled={busy}
                              onChange={() => toggleOptId(prop.id)}
                            />
                            <div className="min-w-0 flex-1 space-y-0.5">
                              <div className="flex flex-wrap items-center gap-2">
                                <strong className="text-ink">Строка {prop.row}</strong>
                                <span className="text-ink-soft">{prop.title}</span>
                              </div>
                              {prop.kind === 'include_clarified' && (
                                <p className="text-emerald-300">
                                  Включить в расчёт смен ({hrs(prop.minutes)}, {prop.windowLabel}) — длительность уже подтверждена на вкладке «Проверка»
                                </p>
                              )}
                              {prop.kind === 'move_unplaced' && (
                                <p className="text-ink-soft">
                                  Перенести неразмещённую работу: <span className="text-amber-200">{prop.fromDay} число</span> →{' '}
                                  <strong className="text-accent">{prop.toDay} число</strong>{' '}
                                  <span className="text-muted">(загрузка {prop.toDay} числа: {prop.beforePct}% → {prop.afterPct}%)</span>
                                </p>
                              )}
                              {prop.kind === 'smooth_peak' && (
                                <p className="text-ink-soft">
                                  Сгладить пик ({hrs(prop.minutes)}): <span className="text-amber-200">{prop.fromDay} число ({prop.fromPct}%, {Math.round(prop.fromMin)} мин)</span> →{' '}
                                  <strong className="text-accent">{prop.toDay} число ({prop.toPctBefore}% → {prop.toPctAfter}% · {employeeName(prop.toWorker)})</strong>
                                </p>
                              )}
                            </div>
                          </label>
                        </li>
                      );
                    })}
                  </ul>

                  <div className="flex flex-wrap items-center gap-2">
                    <Button disabled={busy || activeOptIds.length === 0} onClick={() => void applySelectedProposals()}>
                      {busy ? 'Применяем изменения…' : `Применить выбранные (${activeOptIds.length})`}
                    </Button>
                    <Button variant="secondary" disabled={busy} onClick={() => void save('calculate')}>
                      Пересчитать весь план заново
                    </Button>
                    <Button variant="ghost" disabled={busy} onClick={() => { ask(null); setSelectedOptIds(null); }}>
                      Отмена
                    </Button>
                  </div>
                </>
              ) : (
                <>
                  <p className="rounded-lg border border-emerald-400/25 bg-emerald-500/[0.06] px-3.5 py-2.5 text-sm text-emerald-200">
                    График уже сбалансирован: все доступные работы размещены, пиковая нагрузка {peakPct}% ({Math.round(peakMin)} из {dailyCapacity} мин ТО) в норме, более выгодных переносов внутри допустимых окон нет.
                  </p>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button variant="secondary" disabled={busy} onClick={() => void save('calculate')}>
                      {busy ? 'Пересчитываем…' : 'Всё равно пересчитать заново'}
                    </Button>
                    <Button variant="ghost" disabled={busy} onClick={() => ask(null)}>
                      Закрыть
                    </Button>
                  </div>
                </>
              )}
            </>
          ) : (
            <>
              <p className="text-sm">{message[confirm]}</p>
              <div className="flex flex-wrap gap-2">
                <Button
                  disabled={busy || (confirm === 'assign' && hasBlockingPrevious)}
                  onClick={() =>
                    confirm === 'approve'
                      ? void approveAndIssue({ replacePreviousOrders: hasReplaceablePrevious })
                      : confirm === 'assign'
                        ? void save('assign', hasReplaceablePrevious ? { replace_previous_orders: true } : {})
                        : void save(confirm)
                  }
                >
                  {busy
                    ? 'Выполняем…'
                    : (confirm === 'assign' || confirm === 'approve') && hasReplaceablePrevious
                      ? 'Подтвердить замену'
                      : 'Подтвердить'}
                </Button>
                <Button variant="ghost" disabled={busy} onClick={() => ask(null)}>
                  Отмена
                </Button>
              </div>
            </>
          )}
        </div>
      )}
      {!editor && error}
      {optDiff && (
        <div role="status" className="space-y-2.5 rounded-xl border border-accent/35 bg-accent/[0.06] px-4 py-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="space-y-0.5">
              <p className="font-medium text-ink">
                Итоги оптимизации (v{optDiff.prevRevision} → v{optDiff.currRevision}):{' '}
                {optDiff.moved.length > 0
                  ? `перераспределено смен/слотов — ${optDiff.moved.length}`
                  : 'распределение уже оптимально (переносов внутри окон нет)'}
              </p>
              <p className="text-xs text-muted">
                Пик загрузки: {optDiff.prevPeakPct}% → <strong className="text-ink">{optDiff.currPeakPct}%</strong>
                {(optDiff.prevUnplaced > 0 || optDiff.currUnplaced > 0) && (
                  <> · неразмещённых работ: {optDiff.prevUnplaced} → <strong className="text-ink">{optDiff.currUnplaced}</strong></>
                )}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" variant="secondary" onClick={() => setWsTab('history')}>
                История версий
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setDismissedDiff(true);
                  try { sessionStorage.removeItem(diffStorageKey); } catch { /* ignore */ }
                }}
              >
                Скрыть
              </Button>
            </div>
          </div>
          {optDiff.moved.length > 0 && (() => {
            const parseDay = (s: string) => s.match(/^(\d+)\s*число/)?.[1] ?? '';
            const dayMoves = optDiff.moved.filter(m => parseDay(m.from) && parseDay(m.to) && parseDay(m.from) !== parseDay(m.to));
            const sameDayMoves = optDiff.moved.filter(m => !dayMoves.includes(m));
            const ordered = [...dayMoves, ...sameDayMoves];
            return (
              <div className="space-y-2.5 pt-1">
                <div className="flex flex-wrap gap-2 text-xs">
                  {dayMoves.length > 0 && (
                    <span className="rounded-md bg-[#113834] px-2.5 py-1 font-medium text-[#9bf0e4]">
                      Перенесено на другой день: {dayMoves.length}
                    </span>
                  )}
                  {sameDayMoves.length > 0 && (
                    <span className="rounded-md bg-white/[0.06] px-2.5 py-1 text-muted">
                      Перераспределено между сотрудниками / временем: {sameDayMoves.length}
                    </span>
                  )}
                </div>
                <details open={ordered.length <= 5} className="text-xs text-ink-soft">
                  <summary className="cursor-pointer font-medium text-accent hover:underline">
                    {dayMoves.length > 0
                      ? `Показать подробности (сначала переносы по дням · всего ${ordered.length})`
                      : `Показать таблицу изменений (${ordered.length})`}
                  </summary>
                  <div className="mt-2 max-h-72 overflow-auto rounded-lg border border-[#1a2a31] bg-[#0d171c]">
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 border-b border-[#1a2a31] bg-[#142329] text-[11px] font-medium text-muted">
                        <tr>
                          <th className="px-3 py-2">Строка и работа</th>
                          <th className="px-3 py-2 whitespace-nowrap">Было</th>
                          <th className="px-3 py-2 whitespace-nowrap">Стало</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-[#1a2a31]/70">
                        {ordered.slice(0, 20).map((m, i) => {
                          const isDayChange = parseDay(m.from) && parseDay(m.to) && parseDay(m.from) !== parseDay(m.to);
                          return (
                            <tr key={`${m.row}:${i}`} className="hover:bg-[#142329]/50">
                              <td className="px-3 py-2 max-w-[340px]">
                                <span className="font-mono text-muted">стр. {m.row}</span>{' '}
                                <span className="text-ink">{m.title}</span>
                              </td>
                              <td className="px-3 py-2 whitespace-nowrap text-muted">{m.from}</td>
                              <td className={`px-3 py-2 whitespace-nowrap font-medium ${isDayChange ? 'text-accent' : 'text-ink'}`}>
                                {m.to}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    {ordered.length > 20 && (
                      <p className="border-t border-[#1a2a31] px-3 py-2 text-[11px] text-muted">
                        Показаны первые 20 из {ordered.length} изменений (переносы на другие дни вынесены в начало).
                      </p>
                    )}
                  </div>
                </details>
              </div>
            );
          })()}
        </div>
      )}

      {/* TAB 1: STITCH SCREEN 5 MATRIX CALENDAR + RIGHT INSPECTOR */}
      {wsTab === 'matrix' && (
        <div className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(0,1fr)_350px]">
          <div className="min-w-0 rounded-xl border border-[#1a2a31] bg-[#101c22] overflow-hidden">
            {selectedTaskRow && (
              <div className="flex items-center justify-end border-b border-[#1a2a31] px-4 py-2 text-xs">
                <button
                  type="button"
                  onClick={() => setSelectedTaskRow(null)}
                  className="text-accent hover:underline"
                >
                  Показать все работы смены {selected}
                </button>
              </div>
            )}

            <div className="overflow-x-auto scroll-boundary">
              <table className="w-full border-collapse text-xs">
                <thead>
                  <tr className="border-b border-line/70 bg-canvas-soft/80">
                    <th className="sticky left-0 z-20 min-w-[130px] max-w-[140px] sm:min-w-[240px] sm:max-w-[280px] border-r border-line/70 bg-canvas-soft px-3.5 py-2.5 text-left font-semibold text-ink">
                      Операции по системам
                    </th>
                    {source.days.map((d, i) => {
                      const dayNum = i + 1;
                      const dt = new Date(`${d.date}T12:00:00`);
                      const wd = WEEKDAYS[dt.getDay()];
                      const isWeekend = dt.getDay() === 0 || dt.getDay() === 6;
                      const isSel = selected === dayNum;
                      return (
                        <th
                          key={d.date}
                          onClick={() => {
                            select(dayNum);
                            setSelectedTaskRow(null);
                          }}
                          className={`min-w-[38px] cursor-pointer border-r border-line/40 px-1 py-2 text-center font-medium transition ${
                            isSel
                              ? 'bg-accent/18 text-accent'
                              : isWeekend
                              ? 'bg-white/[0.02] text-muted'
                              : 'text-ink-soft hover:bg-surface-raised'
                          }`}
                        >
                          <button type="button" aria-pressed={isSel} aria-label={`Смена ${d.date}`} className="w-full">
                            <span className="block font-semibold tabular-nums">{String(dayNum).padStart(2, '0')}</span>
                            <span className="text-[10px] opacity-75">{wd}</span>
                          </button>
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  <tr className="border-b border-line/60 bg-surface-raised/45">
                    <td
                      colSpan={source.days.length + 1}
                      className="sticky left-0 px-3.5 py-2 font-semibold text-accent"
                    >
                      <span className="inline-flex items-center gap-2">
                        <span className="h-2 w-2 rounded-full bg-[#e5a94c]" aria-hidden="true" />
                        <span>{source.system} · {source.tasks.length} комплексов</span>
                      </span>
                    </td>
                  </tr>
                  {source.tasks.map(task => (
                    <tr
                      key={task.row}
                      className={`border-b border-line/40 transition hover:bg-surface-raised/35 ${
                        selectedTaskRow === task.row ? 'bg-accent/[0.06]' : ''
                      }`}
                    >
                      <td className="sticky left-0 z-10 max-w-[140px] sm:max-w-[280px] border-r border-line/70 bg-surface px-3.5 py-2.5">
                        <button
                          type="button"
                          onClick={() => setSelectedTaskRow(prev => (prev === task.row ? null : task.row))}
                          className="w-full text-left"
                        >
                          <div className="truncate font-medium text-ink" title={task.title}>
                            {task.title}
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10.5px] text-muted">
                            <span className="rounded bg-surface-raised px-1.5 py-0.2 font-mono text-accent">{task.kind}</span>
                            <span>{task.frequency}</span>
                          </div>
                        </button>
                      </td>
                      {source.days.map((d, i) => {
                        const dayNum = i + 1;
                        const cell = matrixIndex.get(`${task.row}:${dayNum}`);
                        const shiftPct = dailyCapacity > 0 ? (loads[i] * 100) / dailyCapacity : 0;
                        const isSel = selected === dayNum;
                        const chipTone =
                          shiftPct > 100
                            ? 'bg-danger/25 text-danger border-danger/45'
                            : shiftPct > 85
                            ? 'bg-warning/20 text-warning border-warning/40'
                            : 'bg-accent/18 text-accent border-accent/35';
                        return (
                          <td
                            key={d.date}
                            onClick={() => {
                              select(dayNum);
                              setSelectedTaskRow(cell ? task.row : null);
                            }}
                            className={`cursor-pointer border-r border-line/30 px-0.5 py-1.5 text-center align-middle ${
                              isSel ? 'bg-accent/[0.08]' : ''
                            }`}
                          >
                            {cell ? (
                              <button type="button" aria-label={`${task.title}, ${d.date}, ${hrs(cell.minutes)}`}
                                title={`${task.title} · ${hrs(cell.minutes)} (${cell.count}×)`}
                                className={`inline-flex min-w-[30px] items-center justify-center rounded-md border px-1 py-0.5 font-mono text-[10px] font-semibold tabular-nums ${chipTone}`}
                              >
                                {cell.count > 1 ? `${cell.count}×` : compactDur(cell.minutes)}
                              </button>
                            ) : (
                              <span className="text-line/40">·</span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t-2 border-line bg-canvas-soft">
                    <td className="sticky left-0 z-10 border-r border-line/70 bg-canvas-soft px-3.5 py-2.5 font-semibold text-ink">
                      Загрузка смен (% от фонда)
                    </td>
                    {source.days.map((d, i) => {
                      const dayNum = i + 1;
                      const pct = dailyCapacity > 0 ? Math.round((loads[i] * 100) / dailyCapacity) : 0;
                      const isSel = selected === dayNum;
                      const tone =
                        pct > 100
                          ? 'text-danger bg-danger/15'
                          : pct > 85
                          ? 'text-warning bg-warning/12'
                          : 'text-success';
                      return (
                        <td
                          key={d.date}
                          onClick={() => {
                            select(dayNum);
                            setSelectedTaskRow(null);
                          }}
                          className={`cursor-pointer border-r border-line/40 px-0.5 py-2 text-center font-mono text-[11px] font-bold tabular-nums ${tone} ${
                            isSel ? 'ring-1 ring-inset ring-accent' : ''
                          }`}
                        >
                          {pct}%
                        </td>
                      );
                    })}
                  </tr>
                  <SiteLoadFooterRow
                    siteLoad={plan.site_load}
                    selected={selected}
                    onSelectDay={dayNum => {
                      select(dayNum);
                      setSelectedTaskRow(null);
                    }}
                  />
                </tfoot>
              </table>
            </div>
          </div>

          {/* Right Slide-in Inspector Panel (Stitch Screen 5) */}
          <aside className={`${panel} space-y-4`}>
            <div className="flex items-start justify-between gap-2 border-b border-line/70 pb-3">
              <div>
                <div className="text-xs font-medium text-muted">
                  Смена № {selected} · сотрудников: {workerCount}
                </div>
                <h4 className="mt-0.5 text-base font-semibold text-ink">{day.date.split('-').reverse().join('.')}</h4>
              </div>
              <span
                className={`rounded-full px-2.5 py-1 font-mono text-xs font-bold tabular-nums ${
                  selectedDayPct > 100
                    ? 'bg-danger/15 text-danger'
                    : selectedDayPct > 85
                    ? 'bg-warning/15 text-warning'
                    : 'bg-accent/15 text-accent'
                }`}
              >
                {selectedDayPct}%
              </span>
            </div>

            <div className="text-xs text-muted flex items-center justify-between">
              <span>Занято: <strong className="text-ink">{hrs(loads[selected - 1])}</strong></span>
              <span>Фонд: {hrs(dailyCapacity)} · {workerCount} чел.</span>
            </div>

            <SiteLoadDayBreakdown
              day={plan.site_load?.days?.[selected - 1]}
              show={Boolean(plan.site_load?.show_total_row)}
            />

            {selectedDayPct > 85 && (
              <div className="rounded-xl border border-warning/40 bg-warning/10 p-3 text-xs text-warning space-y-1.5">
                <strong>
                  {selectedDayPct > 100 ? 'Перегрузка смены!' : 'Пиковая загрузка смены'} ({selectedDayPct}%)
                </strong>
                <p className="text-ink-soft">
                  Откройте вкладку «Нагрузка и ресурсы», чтобы перенести работу или скорректировать норму в Excel в 1 клик.
                </p>
                <button
                  type="button"
                  onClick={() => setWsTab('resources')}
                  className="font-semibold text-accent hover:underline"
                >
                  Открыть рекомендации →
                </button>
              </div>
            )}

            <div className="max-h-[460px] overflow-y-auto space-y-2.5 pr-1 scroll-boundary">
              {!plan.revision &&
                day.jobs.map((j, i) => (
                  <div hidden={!!selectedTaskRow&&j.row!==selectedTaskRow} className="rounded-xl border border-line/60 bg-canvas-soft/60 p-3 text-xs" key={i}>
                    <div className="font-semibold text-accent">
                      {j.period} · {hrs(j.minutes)} · {tasks.get(j.row)?.kind}
                    </div>
                    <div className="mt-1 text-sm font-medium text-ink">{tasks.get(j.row)?.title}</div>
                  </div>
                ))}

              {filteredDayJobs.map(j => (
                <details key={`${plan.revision}:${j.id}`} className="rounded-xl border border-line/60 bg-canvas-soft/60 p-3 text-xs">
                  <summary className="cursor-pointer list-none space-y-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono font-semibold text-accent tabular-nums">
                        {j.start.slice(11)}–{j.end.slice(11)}
                      </span>
                      <span className="text-muted tabular-nums">
                        {j.kind} · {hrs(j.duration)}
                      </span>
                    </div>
                    <div className="text-[13px] font-medium text-ink">{j.title}</div>
                    <div className="text-[11px] text-muted">{employeeName(j.worker)}</div>
                    {j.order && <div className="font-mono text-[11px] text-accent">Наряд {j.order}</div>}
                  </summary>
                  <div className="mt-2.5 space-y-2 border-t border-line/50 pt-2 text-xs">
                    <p className="text-muted">
                      {employeeName(j.worker)} · {j.period} · окно {j.window.join('–')} · норма {hrs(j.minutes)} · стр. {j.row}
                    </p>
                    <ul className="list-inside list-disc space-y-0.5 text-ink-soft">
                      {tasks
                        .get(j.row)
                        ?.parts.filter(p => !j.points || j.points.includes(p.row))
                        .map(p => (
                          <li key={p.row}>
                            {p.row}. {p.title}
                          </li>
                        ))}
                    </ul>
                    {draft && (
                      <div className="flex flex-wrap gap-2 pt-1">
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy || !!editor || !!confirm}
                          onClick={() => edit({ job: j, day: j.day, time: clock(j.offset), worker: j.worker })}
                        >
                          Перенести
                        </Button>
                        {j.locked && (
                          <Button
                            size="sm"
                            variant="ghost"
                            disabled={busy || !!editor || !!confirm}
                            onClick={() => void save('unlock', { job_id: j.id })}
                          >
                            Снять закрепление
                          </Button>
                        )}
                      </div>
                    )}
                  </div>
                </details>
              ))}
            </div>

            {editor && draft && (
              <div className="space-y-3 rounded-xl border border-accent bg-canvas-soft p-3" role="group" aria-label="Перенос работы">
                <p className="text-xs font-semibold text-ink">{editor.job.title}</p>
                <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
                  <label className="space-y-1">
                    <span className="text-muted">Смена</span>
                    <select
                      autoFocus
                      className={`${field} w-full`}
                      value={editor.day}
                      onChange={e => edit({ ...editor, day: Number(e.target.value) })}
                    >
                      {source.days.map(
                        (d, i) =>
                          i + 1 >= editor.job.window[0] &&
                          i + 1 <= editor.job.window[1] && (
                            <option key={i} value={i + 1}>
                              {i + 1} · {d.date.split('-').reverse().slice(0, 2).join('.')}
                            </option>
                          ),
                      )}
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="text-muted">Сотрудник</span>
                    <select
                      className={`${field} w-full`}
                      value={editor.worker}
                      onChange={e => edit({ ...editor, worker: Number(e.target.value) })}
                    >
                      {workerSlots.map(slot => (
                        <option key={slot} value={slot}>
                          {employeeName(slot)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="text-muted">Начало</span>
                    <input
                      className={`${field} w-full`}
                      type="time"
                      value={editor.time}
                      onChange={e => edit({ ...editor, time: e.target.value })}
                    />
                  </label>
                </div>
                {error}
                <div className="flex gap-2">
                  <Button
                    size="sm"
                    disabled={busy || !editor.time}
                    onClick={() => void save('move', { job_id: editor.job.id, day: editor.day, time: editor.time, worker: editor.worker })}
                  >
                    Сохранить
                  </Button>
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={busy}
                    onClick={() => {
                      edit(null);
                      fail('');
                    }}
                  >
                    Отмена
                  </Button>
                </div>
              </div>
            )}
          </aside>
        </div>
      )}

      {/* TAB 2: RESOURCES, LOAD CHART & RECOMMENDATIONS ("Хватит ли сотрудников?") */}
      {wsTab === 'resources' && (
        <div className="space-y-5">
          {!historical && !plan.replaced && !plan.stopped && (
            <PlanRecommendations
              source={source}
              loads={loads}
              jobs={plan.jobs}
              workerCount={workerCount}
              revision={plan.revision}
              draft={draft}
              canRevise={!readOnly && (plan.state === 'approved' || plan.state === 'released')}
              canConfigure={canConfigure}
              assigned={plan.action === 'assign'}
              busy={busy}
              onSelectDay={d => {
                select(d);
                setWsTab('matrix');
              }}
              onApplyMove={(jobId, targetDay, time) => void save('rebalance_move', { job_id: jobId, day: targetDay, time })}
              onOpenExcelRow={openExcelRow}
              onOpenExcelAutoFix={openExcelAutoFix}
              onStartRevise={() => ask('revise')}
              onApplyConfigure={({ shift_hours, to_share }) =>
                void save('configure', {
                  scenario_year: Number(scenarioYear),
                  shift_hours,
                  to_share,
                })
              }
            />
          )}

          {!!plan.revision && (
            <PlanLoadChart
              days={source.days}
              loads={loads}
              jobs={plan.jobs}
              capacity={dailyCapacity}
              workerCapacity={source.capacity}
              workers={workerSlots}
              workerLabels={employeeLabels}
              workerLoads={workerLoads}
              selectedDay={selected}
              onSelectDay={d => {
                select(d);
                setWsTab('matrix');
              }}
            />
          )}

          <div className={`${panel} space-y-3`}>
            <h4 className="text-base font-semibold text-ink">Распределение нагрузки по сотрудникам</h4>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {workerSlots.map((slot, index) => {
                const workerHours = workerLoads.reduce((sum, row) => sum + (row[index] ?? 0), 0) / 60;
                const employeeOrders = plan.jobs.filter(j => j.worker === slot).length;
                return (
                  <div key={slot} className="rounded-xl border border-line/60 bg-canvas-soft/60 p-4">
                    <div className="text-sm font-semibold text-ink">{employeeName(slot)}</div>
                    <div className="mt-1 text-2xl font-bold text-accent tabular-nums">{num(workerHours)} ч</div>
                    <div className="mt-0.5 text-xs text-muted">{employeeOrders} работ · доступен в {source.days.length} сменах</div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: WORKS LIST */}
      {wsTab === 'works' && <div>{works}</div>}
      {wsTab === 'unplaced' && (
        <div className={`${panel} space-y-4`}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <h4 className="text-base font-semibold text-ink">Неразмещённые работы · {plan.unplaced?.length ?? 0}</h4>
              <p className="text-sm text-muted">
                {unplacedSuggestions.size > 0
                  ? 'Работы не помещаются в текущий фонд или допустимые окна. Ниже предложены ближайшие свободные дни для переноса.'
                  : 'Для этих работ не хватает данных в исходном файле (например, длительности). Укажите их во вкладке «Проверка» или в таблице Excel.'}
              </p>
            </div>
            {canConfigure && (
              <Button size="sm" variant="secondary" onClick={() => setWsTab('basis')}>
                Изменить фонд смены
              </Button>
            )}
          </div>
          <div className="divide-y divide-line/60">
            {(plan.unplaced ?? []).map((item, index) => {
              const sug = unplacedSuggestions.get(index);
              return (
                <article key={`${item.id ?? item.row}:${index}`} className="space-y-2 py-3.5 text-sm">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="space-y-0.5">
                      <strong className="text-ink">Строка {item.row} · {item.title || 'Без названия'}</strong>
                      <p className="text-xs text-muted">
                        {[
                          item.kind,
                          item.period && item.period !== 'окно' ? item.period : null,
                          item.minutes != null ? `${hrs(item.minutes)}` : null,
                          (() => {
                            const w = item.window as unknown;
                            if (!Array.isArray(w) || !w.length) return null;
                            const pair = Array.isArray(w[0]) ? w[0] : w;
                            return pair.length >= 2 ? `окно ${pair[0]}–${pair[1]}` : `день ${pair[0]}`;
                          })(),
                        ].filter(Boolean).join(' · ')}
                      </p>
                    </div>
                  </div>
                  <p className="text-amber-200">{item.reason}</p>
                  {sug && !readOnly && (
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-accent/25 bg-accent/[0.05] px-3 py-2 text-xs">
                      <span className="text-ink-soft">
                        Рекомендация: перенести с <strong className="text-ink">{sug.fromDay}</strong> на{' '}
                        <strong className="text-accent">{sug.toDay} число</strong> · загрузка {sug.toDay} числа:{' '}
                        {sug.beforePct}% → {sug.afterPct}%
                      </span>
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          size="sm"
                          disabled={busy}
                          onClick={() =>
                            openExcelAutoFix({
                              mode: 'move',
                              row: item.row,
                              title: item.title || `Строка ${item.row}`,
                              fromDay: sug.fromDay,
                              toDay: sug.toDay,
                              fromPct: 100,
                              afterPct: sug.afterPct,
                            })
                          }
                        >
                          Перенести на {sug.toDay} число
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy}
                          onClick={() => openExcelRow(item.row, `Перенесите отметку на свободный день (например, ${sug.toDay} число)`)}
                        >
                          Открыть в Excel
                        </Button>
                      </div>
                    </div>
                  )}
                  {!sug && !readOnly && (
                    <div className="flex flex-wrap gap-2">
                      {item.reason?.toLowerCase().includes('длительност') && (
                        <Button
                          size="sm"
                          disabled={busy}
                          onClick={() => {
                            const nextP = new URLSearchParams(params);
                            nextP.set('tab', 'review');
                            setParams(nextP);
                          }}
                        >
                          Указать длительность во вкладке «Проверка» →
                        </Button>
                      )}
                      <Button
                        size="sm"
                        variant="secondary"
                        disabled={busy}
                        onClick={() => openExcelRow(item.row, item.reason || 'Скорректируйте длительность или день выполнения')}
                      >
                        Открыть строку в Excel
                      </Button>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        </div>
      )}
      {/* TAB 4: VERSION HISTORY */}
      {wsTab === 'history' && (
        <div className={`${panel} space-y-3`}>
          <h4 className="text-base font-semibold text-ink">История версий плана</h4>
          {!plan.history.length ? (
            <p className="text-sm text-muted">План ещё не рассчитывался. Нажмите «Сформировать план ТО».</p>
          ) : (
            <ul className="divide-y divide-line/60">
              {plan.history.map(h => (
                <li key={h.revision} className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm">
                  <div>
                    <span className="font-mono font-semibold text-accent">v{h.revision}</span>
                    <span className="ml-2 text-ink">{actions[h.action]}</span>
                    {h.revision === plan.revision && (
                      <span className="ml-2 rounded-full bg-accent/15 px-2 py-0.5 text-xs text-accent">Текущая</span>
                    )}
                  </div>
                  <div className="flex gap-2">
                    <Button size="sm" variant="ghost" onClick={() => version(h.revision)}>
                      Открыть
                    </Button>
                    <a className={buttonClassName('secondary')} href={`${path}/export.xlsx?revision=${h.revision}`}
                      title="Скачать Excel по дням: дата, сотрудник, работы и минуты">
                      Excel по дням
                    </a>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {/* TAB 5: BASIS & SCENARIO */}
      {wsTab === 'basis' && (
        <div className={`${panel} space-y-4`}>
          <h4 className="text-base font-semibold text-ink">Параметры сценария и основание расчёта</h4>
          {canConfigure && (
            <div className="flex flex-wrap items-end gap-3 rounded-xl border border-line/70 bg-canvas-soft/60 p-4">
              <label className="text-xs text-ink-soft">
                Год расчёта
                <input
                  className={`${field} mt-1 block w-28`}
                  type="number"
                  min={2024}
                  max={2100}
                  disabled={busy}
                  value={scenarioYear}
                  onChange={e => setScenarioYear(e.target.value)}
                />
              </label>
              <label className="text-xs text-ink-soft">
                Фонд смены, ч
                <input
                  className={`${field} mt-1 block w-28`}
                  type="number"
                  min={1}
                  max={24}
                  step={0.5}
                  disabled={busy}
                  value={shiftHours}
                  onChange={e => setShiftHours(e.target.value)}
                />
              </label>
              <label className="text-xs text-ink-soft">
                Доля ТО, %
                <input
                  className={`${field} mt-1 block w-28`}
                  type="number"
                  min={10}
                  max={100}
                  step="any"
                  disabled={busy}
                  value={toSharePct}
                  onChange={e => setToSharePct(e.target.value)}
                />
              </label>
              <Button
                size="sm"
                variant="secondary"
                disabled={busy}
                onClick={() =>
                  void save('configure', {
                    scenario_year: Number(scenarioYear),
                    shift_hours: Number(shiftHours),
                    to_share: toSharePct===initialPct?initialShare:Number(toSharePct)/100,
                  })
                }
              >
                Применить и пересчитать
              </Button>
            </div>
          )}
          <div className="space-y-2 text-sm text-ink-soft">
            <p>{[source.source, source.parameters, source.roster].filter(Boolean).join(' · ')}</p>
            {source.review.map(r => (
              <p key={r} className="text-xs text-muted">
                • {r}
              </p>
            ))}
            <details className="pt-1 text-xs text-muted">
              <summary className="cursor-pointer hover:text-ink">Технические детали файла</summary>
              <p className="mt-1 break-all font-mono">SHA-256: {source.sha256}</p>
            </details>
          </div>
        </div>
      )}
    </section>
  );
}

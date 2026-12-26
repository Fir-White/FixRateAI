import { useEffect, useState } from 'react';
import { request } from '@/shared/api/request';
import { workbooks, type WorkbookCellsSaved, type WorkbookSheetRow } from '@/shared/api/workbooks';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button, buttonClassName } from '@/shared/ui/Button';
import { Callout } from '@/shared/ui/Callout';
import { Modal } from '@/shared/ui/Modal';
import { ErrorState, LoadingState } from '@/shared/ui/States';
import { WorkbookDataGrid } from './WorkbookDataGrid';

const analysesBase = '/api/v1/maintenance/document-analyses';

export type ExcelAutoFixRequest =
  | {
      mode: 'move';
      row: number;
      fromDay: number;
      toDay: number;
      title: string;
      fromPct?: number;
      afterPct?: number;
    }
  | {
      mode: 'norm';
      row: number;
      day: number;
      partRows: number[];
      currentMin: number;
      targetMin: number;
      title: string;
      fromPct?: number;
      afterPct?: number;
    };

type CellChange = {
  row: number;
  col: string;
  label: string;
  before: string;
  after: string;
};

type AutoFixProposal = {
  sheet: string;
  edits: { row: number; values: Record<string, string>; registry_revision: string | null }[];
  changes: CellChange[];
};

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

function detectHoursColumn(rows: WorkbookSheetRow[]): { hoursCol: string | null; titleCol: string | null } {
  let hoursCol: string | null = null;
  let titleCol: string | null = null;
  for (const r of rows.slice(0, 15)) {
    for (const [col, raw] of Object.entries(r.values)) {
      const text = (raw ?? '').trim().toLowerCase();
      if (!hoursCol && (text.includes('время на опер') || text.includes('норма') || text.includes('часы'))) {
        hoursCol = col;
      }
      if (!titleCol && (text.includes('наименование') || text.includes('операц'))) {
        titleCol = col;
      }
    }
    if (hoursCol) break;
  }
  return { hoursCol, titleCol };
}

function parseHoursNum(raw: string): number | null {
  const cleaned = raw.trim().replace(',', '.');
  if (!cleaned) return null;
  const n = Number(cleaned);
  return Number.isFinite(n) && n > 0 ? n : null;
}

function formatHoursExcel(n: number): string {
  const rounded = Math.max(0.05, Math.round(n * 100) / 100);
  return String(rounded);
}

type ResyncPreview = {
  analysisId: string;
  version: number;
  sheet: string;
  month: string;
  draftJobs: number;
  excluded: number;
  tasksCount: number;
};

export function AnalysisExcelEditor({
  bookId,
  version,
  initialSheet = '',
  focusRow = null,
  focusColumn = '',
  focusNonce = '',
  focusHint = '',
  autoFix = null,
  onDismissHint,
  mayEdit,
  onSynced,
  onOpenPlan,
}: {
  bookId: string;
  version: number;
  initialSheet?: string;
  focusRow?: number | null;
  focusColumn?: string;
  focusNonce?: string;
  focusHint?: string;
  autoFix?: ExcelAutoFixRequest | null;
  onDismissHint?: () => void;
  mayEdit: boolean;
  onSynced: (analysisId: string, newVersion: number, sheet: string, openPlan?: boolean) => void;
  onOpenPlan: () => void;
}) {
  const [syncing, setSyncing] = useState(false);
  const [applying, setApplying] = useState(false);
  const [syncError, setSyncError] = useState('');
  const [syncNotice, setSyncNotice] = useState('');
  const [pendingDiff, setPendingDiff] = useState<ResyncPreview | null>(null);
  const [proposal, setProposal] = useState<AutoFixProposal | null>(null);
  const [proposalLoading, setProposalLoading] = useState(false);
  const [proposalError, setProposalError] = useState('');
  const [openingLatest, setOpeningLatest] = useState(false);

  const bookQuery = useApiQuery(
    () => workbooks.details(bookId, version, true),
    [bookId, version],
    undefined,
    `analysis-workbook:${bookId}:${version}`,
  );

  const autoFixKey = autoFix
    ? autoFix.mode === 'move'
      ? `move:${autoFix.row}:${autoFix.fromDay}:${autoFix.toDay}`
      : `norm:${autoFix.row}:${autoFix.partRows.join(',')}:${autoFix.targetMin}`
    : '';

  useEffect(() => {
    if (!autoFix) {
      setProposal(null);
      setProposalError('');
      setProposalLoading(false);
      return;
    }
    let cancelled = false;
    setProposalLoading(true);
    setProposalError('');
    setProposal(null);
    (async () => {
      try {
        const firstPage = await workbooks.cells(bookId, version, initialSheet, 0, '', true);
        if (cancelled) return;
        const pageCache = new Map<number, WorkbookSheetRow[]>();
        pageCache.set(0, firstPage.rows);

        const loadRow = async (rowNum: number): Promise<WorkbookSheetRow | undefined> => {
          for (const rows of pageCache.values()) {
            const hit = rows.find((r) => r.number === rowNum);
            if (hit) return hit;
          }
          if (firstPage.limit > 0) {
            const approxOffset = Math.max(0, Math.floor((rowNum - 1) / firstPage.limit) * firstPage.limit);
            if (!pageCache.has(approxOffset)) {
              const p = await workbooks.cells(bookId, version, firstPage.sheet, approxOffset, '', true);
              if (cancelled) return undefined;
              pageCache.set(approxOffset, p.rows);
              const hit = p.rows.find((r) => r.number === rowNum);
              if (hit) return hit;
            }
            for (let off = firstPage.limit; off < firstPage.total; off += firstPage.limit) {
              if (pageCache.has(off)) continue;
              const p = await workbooks.cells(bookId, version, firstPage.sheet, off, '', true);
              if (cancelled) return undefined;
              pageCache.set(off, p.rows);
              const hit = p.rows.find((r) => r.number === rowNum);
              if (hit) return hit;
            }
          }
          return undefined;
        };

        if (autoFix.mode === 'move') {
          const dayCols = detectDayColumns(firstPage.rows);
          const fromCol = dayCols[autoFix.fromDay];
          const toCol = dayCols[autoFix.toDay];
          if (!fromCol || !toCol) {
            setProposalError('Не удалось определить столбцы дней месяца в этой таблице Excel. Отредактируйте строку вручную.');
            return;
          }
          const targetRow = await loadRow(autoFix.row);
          if (cancelled) return;
          if (!targetRow) {
            setProposalError(`Строка №${autoFix.row} не найдена на листе «${firstPage.sheet}».`);
            return;
          }
          const fromVal = (targetRow.values[fromCol] ?? '').trim();
          const toVal = (targetRow.values[toCol] ?? '').trim();
          const fallbackMark =
            Object.values(dayCols)
              .map((c) => (targetRow.values[c] ?? '').trim())
              .find(Boolean) || 'ТО';
          const mark = fromVal || fallbackMark;
          const changes: CellChange[] = [];
          const nextValues: Record<string, string> = {};
          if (fromVal) {
            changes.push({ row: targetRow.number, col: fromCol, label: `${autoFix.fromDay}-е число`, before: fromVal, after: '' });
            nextValues[fromCol] = '';
          }
          if (!toVal) {
            changes.push({ row: targetRow.number, col: toCol, label: `${autoFix.toDay}-е число`, before: '', after: mark });
            nextValues[toCol] = mark;
          }
          if (!changes.length) {
            setProposalError(`В строке №${autoFix.row} день ${autoFix.fromDay} уже пуст, а день ${autoFix.toDay} уже отмечен.`);
            return;
          }
          setProposal({
            sheet: firstPage.sheet,
            edits: [{ row: targetRow.number, values: nextValues, registry_revision: targetRow.registry_revision }],
            changes,
          });
        } else {
          const { hoursCol, titleCol } = detectHoursColumn(firstPage.rows);
          if (!hoursCol) {
            setProposalError('Не удалось определить столбец нормы времени («Время на опер. Ч») в этой таблице.');
            return;
          }
          const rowNums = autoFix.partRows.length ? autoFix.partRows : [autoFix.row];
          const loadedRows: WorkbookSheetRow[] = [];
          for (const rn of rowNums) {
            const r = await loadRow(rn);
            if (cancelled) return;
            if (r) loadedRows.push(r);
          }
          const numericRows = loadedRows
            .map((r) => ({ row: r, val: parseHoursNum(r.values[hoursCol] ?? '') }))
            .filter((x): x is { row: WorkbookSheetRow; val: number } => x.val !== null);
          if (!numericRows.length) {
            setProposalError(`В столбце ${hoursCol} не найдены числовые нормы времени для строки №${autoFix.row}.`);
            return;
          }
          const curHoursSum = numericRows.reduce((acc, x) => acc + x.val, 0);
          const targetHours = Math.max(0.5, autoFix.targetMin / 60);
          const rawRatio =
            autoFix.currentMin > 0
              ? autoFix.targetMin / autoFix.currentMin
              : targetHours / curHoursSum;
          const ratio = Math.min(0.92, Math.max(0.25, rawRatio));
          const edits: AutoFixProposal['edits'] = [];
          const changes: CellChange[] = [];
          for (const { row: r, val } of numericRows) {
            const nextStr = formatHoursExcel(val * ratio);
            const beforeStr = (r.values[hoursCol] ?? '').trim();
            if (nextStr === beforeStr) continue;
            edits.push({ row: r.number, values: { [hoursCol]: nextStr }, registry_revision: r.registry_revision });
            const label = (titleCol ? (r.values[titleCol] ?? '').trim() : '') || `Строка ${r.number}`;
            changes.push({
              row: r.number,
              col: hoursCol,
              label: label.length > 48 ? `${label.slice(0, 48)}…` : label,
              before: `${beforeStr} ч`,
              after: `${nextStr} ч`,
            });
          }
          if (!edits.length) {
            setProposalError('Нормы времени уже находятся на минимальном уровне.');
            return;
          }
          setProposal({ sheet: firstPage.sheet, edits, changes });
        }
      } catch (err) {
        if (!cancelled) {
          setProposalError(err instanceof Error ? err.message : 'Не удалось подготовить правку Excel.');
        }
      } finally {
        if (!cancelled) setProposalLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [bookId, version, initialSheet, autoFixKey]);

  async function applyAutoFixProposal() {
    if (!proposal || !autoFix || applying || syncing) return;
    setApplying(true);
    setSyncError('');
    setSyncNotice('');
    try {
      const reason =
        autoFix.mode === 'move'
          ? `Автоисправление пика смены №${autoFix.fromDay} → №${autoFix.toDay} (строка ${autoFix.row})`
          : `Корректировка норм времени для разгрузки смены №${autoFix.day} (строка ${autoFix.row})`;
      const saved = await workbooks.saveCells(
        bookId,
        version,
        {
          sheet: proposal.sheet,
          request_id: crypto.randomUUID(),
          edits: proposal.edits,
          added: [],
          reason,
        },
        true,
      );
      const savedBook = saved.workbook;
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
      try {
        await request(`${analysesBase}/${encodeURIComponent(nextRun.analysis_id)}/training-plan`, {
          method: 'POST',
          body: JSON.stringify({
            action: 'calculate',
            expected_revision: 0,
            request_id: crypto.randomUUID(),
          }),
        });
      } catch (error) {
        setProposal(null);
        setSyncError(`Версия ${savedBook.version} сохранена. Проверьте черновик в документах. ${error instanceof Error?error.message:''}`);
        return;
      }
      setProposal(null);
      onSynced(nextRun.analysis_id, savedBook.version, proposal.sheet, true);
    } catch (err) {
      setSyncError(err instanceof Error ? err.message : 'Не удалось применить правку в Excel.');
    } finally {
      setApplying(false);
    }
  }

  async function handleSaved(result: WorkbookCellsSaved, sheet: string) {
    const savedBook = result.workbook;
    setSyncing(true);
    setSyncError('');
    setSyncNotice('');
    try {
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
      try {
        const diff = await request<{
          month: string;
          draft_jobs: number;
          excluded: number;
          tasks_count: number;
        }>(`${analysesBase}/${encodeURIComponent(nextRun.analysis_id)}/training-plan`, {
          method: 'POST',
          body: JSON.stringify({
            action: 'resync_preview',
            expected_revision: 0,
            request_id: crypto.randomUUID(),
          }),
        });
        setPendingDiff({
          analysisId: nextRun.analysis_id,
          version: savedBook.version,
          sheet,
          month: diff.month,
          draftJobs: diff.draft_jobs,
          excluded: diff.excluded,
          tasksCount: diff.tasks_count,
        });
      } catch {
        setSyncNotice(
          `Версия ${savedBook.version} сохранена. Проверьте результат обработки. Наряды не изменялись.`,
        );
        onSynced(nextRun.analysis_id, savedBook.version, sheet);
      }
    } catch (err) {
      setSyncError(
        err instanceof Error
          ? `Файл сохранён (v${savedBook.version}), но пересчёт плана не удался: ${err.message}`
          : `Файл сохранён (v${savedBook.version}), но пересчёт плана не удался.`,
      );
    } finally {
      setSyncing(false);
    }
  }

  async function confirmSync() {
    if (!pendingDiff || applying) return;
    setApplying(true);
    setSyncError('');
    try {
      await request(
        `${analysesBase}/${encodeURIComponent(pendingDiff.analysisId)}/training-plan`,
        {
          method: 'POST',
          body: JSON.stringify({
            action: 'calculate',
            expected_revision: 0,
            request_id: crypto.randomUUID(),
          }),
        },
      );
      const done = pendingDiff;
      setPendingDiff(null);
      onSynced(done.analysisId, done.version, done.sheet, true);
    } catch (err) {
      setSyncError(err instanceof Error ? err.message : 'Не удалось применить изменения к плану.');
    } finally {
      setApplying(false);
    }
  }

  if (bookQuery.status === 'loading') {
    return <LoadingState label="Открываем исходную таблицу Excel…" />;
  }
  if (bookQuery.status === 'error') {
    return <ErrorState description={bookQuery.error} />;
  }

  const book = bookQuery.data;

  async function openLatestVersion(latestVersion: number, sheet?: string) {
    if (openingLatest || syncing || applying || latestVersion <= book.version) return;
    setOpeningLatest(true);
    setSyncError('');
    try {
      const target = await workbooks.details(bookId, latestVersion, true);
      const nextRun = await request<{ analysis_id: string }>(`${analysesBase}/existing`, {
        method: 'POST',
        body: JSON.stringify({
          request_id: crypto.randomUUID(),
          book_id: target.book_id,
          version: target.version,
          source_sha256: target.sha256,
          external_consent: false,
          include_analysis: true,
        }),
      });
      onSynced(nextRun.analysis_id, target.version, sheet || initialSheet, false);
    } catch (err) {
      setSyncError(err instanceof Error ? err.message : 'Не удалось открыть актуальную версию книги.');
    } finally {
      setOpeningLatest(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-line/70 bg-surface px-5 py-3.5 text-sm">
        <div className="min-w-0 space-y-0.5">
          <p className="font-semibold text-ink">
            Исходная таблица Excel · {book.filename} (v{book.version})
          </p>
          <p className="text-xs text-muted">
            Редактируйте ячейки двойным кликом или Enter. Сохранение создаёт версию книги и не меняет выданные наряды.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <a
            href={workbooks.download(book.book_id, book.version, true)}
            className={buttonClassName('secondary', 'sm')}
          >
            Скачать .xlsx
          </a>
          <Button type="button" size="sm" variant="primary" onClick={onOpenPlan}>
            Перейти к плану ТО
          </Button>
        </div>
      </div>

      {autoFix && (
        <section
          aria-label="Подтверждение автоисправления в Excel"
          className="space-y-3 rounded-2xl border border-accent/45 bg-accent/[0.06] p-5 text-sm"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="space-y-1">
              <p className="text-xs font-semibold uppercase tracking-wide text-accent">
                Предлагаемое исправление в Excel · строка №{autoFix.row}
              </p>
              <p className="font-semibold text-ink">{autoFix.title}</p>
              <p className="text-xs text-muted">
                {autoFix.mode === 'move'
                  ? `Разгрузка смены №${autoFix.fromDay} → перенос на смену №${autoFix.toDay}${
                      autoFix.fromPct && autoFix.afterPct
                        ? ` (загрузка смены №${autoFix.fromDay}: ${autoFix.fromPct}% → ~${autoFix.afterPct}%)`
                        : ''
                    }`
                  : `Снижение нормы времени в столбце «Время на опер. Ч» для разгрузки смены №${autoFix.day}${
                      autoFix.fromPct && autoFix.afterPct
                        ? ` (загрузка смены №${autoFix.day}: ${autoFix.fromPct}% → ~${autoFix.afterPct}%)`
                        : ''
                    }`}
              </p>
            </div>
          </div>

          {proposalLoading && (
            <p className="text-xs text-muted">Готовим изменение ячеек в таблице Excel…</p>
          )}
          {proposalError && <Callout tone="warning">{proposalError}</Callout>}

          {proposal && (
            <>
              <div className="max-h-60 overflow-auto rounded-xl border border-line/70 bg-surface">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 border-b border-line/60 bg-surface text-muted">
                    <tr>
                      <th className="px-3 py-2 font-medium">Ячейка Excel</th>
                      <th className="px-3 py-2 font-medium">
                        {autoFix.mode === 'move' ? 'Дата' : 'Позиция'}
                      </th>
                      <th className="px-3 py-2 font-medium">Было</th>
                      <th className="px-3 py-2 font-medium">Станет</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-line/50">
                    {proposal.changes.map((c) => (
                      <tr key={`${c.col}${c.row}`}>
                        <td className="px-3 py-2 font-mono font-semibold text-accent">
                          {c.col}{c.row}
                        </td>
                        <td className="px-3 py-2 text-ink-soft">{c.label}</td>
                        <td className="px-3 py-2 text-muted">
                          {c.before ? (
                            <span className="rounded bg-rose-400/15 px-1.5 py-0.5 text-rose-200 line-through">
                              {c.before}
                            </span>
                          ) : (
                            <span className="italic opacity-70">пусто</span>
                          )}
                        </td>
                        <td className="px-3 py-2 text-ink">
                          {c.after ? (
                            <span className="rounded bg-emerald-400/15 px-1.5 py-0.5 font-semibold text-emerald-200">
                              {c.after}
                            </span>
                          ) : (
                            <span className="italic text-muted">пусто (убрано)</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                <p className="text-xs font-medium text-ink-soft">
                  Всё верно? Применить эту правку в Excel, сохранить новую версию и пересчитать план?
                </p>
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    disabled={!mayEdit || applying || syncing}
                    onClick={() => void applyAutoFixProposal()}
                  >
                    {applying ? 'Исправляем Excel и пересчитываем…' : 'Да, исправить и обновить план'}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={applying || syncing}
                    onClick={onOpenPlan}
                  >
                    Нет, отменить
                  </Button>
                </div>
              </div>
            </>
          )}
        </section>
      )}
      {!autoFix && focusHint && (
        <Callout tone="warning">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>
              {focusRow ? <strong>Строка №{focusRow}{focusColumn?` · столбец ${focusColumn}`:''} · </strong> : null}
              {focusHint}
            </span>
            {onDismissHint && (
              <Button type="button" size="sm" variant="ghost" onClick={onDismissHint}>
                Скрыть подсказку
              </Button>
            )}
          </div>
        </Callout>
      )}
      {syncing && (
        <Callout>
          Сохраняем новую версию Excel и рассчитываем сводку изменений (diff)…
        </Callout>
      )}
      {openingLatest && <Callout>Открываем актуальную версию книги…</Callout>}
      {syncNotice && (
        <Callout tone="success">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span>{syncNotice}</span>
            <Button type="button" size="sm" variant="secondary" onClick={onOpenPlan}>
              Открыть обновлённый план →
            </Button>
          </div>
        </Callout>
      )}
      {syncError && <Callout tone="danger">{syncError}</Callout>}

      <WorkbookDataGrid
        key={`${book.book_id}:${book.version}`}
        book={book}
        initialSheet={initialSheet}
        mayEdit={mayEdit && !syncing && !applying && !openingLatest}
        includeAnalysis
        kind={book.document_type}
        metadata={() => null}
        workspaceActions={() => null}
        scheduleIssues={[]}
        checkingSchedule={false}
        keepCalendarCurrent={false}
        scheduleUpdateFailed={false}
        report={() => null}
        onDiscardSettings={() => {}}
        onClose={onOpenPlan}
        onLatest={(latestVersion, sheet) => void openLatestVersion(latestVersion, sheet)}
        onSaved={(result, sheet) => {
          void handleSaved(result, sheet);
        }}
        focusCell={focusRow ? {row: focusRow, column: focusColumn || undefined, sheet: initialSheet || undefined, nonce: focusNonce || undefined} : null}
      />

      <Modal
        open={pendingDiff !== null}
        title="Подготовить черновик плана?"
        description={
          pendingDiff
            ? `Книга сохранена. Версия ${pendingDiff.version} · период ${pendingDiff.month}.`
            : undefined
        }
        onClose={() => {
          if (!applying && pendingDiff) onSynced(pendingDiff.analysisId,pendingDiff.version,pendingDiff.sheet);
        }}
      >
        {pendingDiff && (
          <div className="space-y-4 text-sm">
            <dl className="grid grid-cols-3 gap-3">
              <div className="rounded-xl border border-line/70 bg-canvas-soft p-3">
                <dt className="text-xs text-muted">Комплексов</dt>
                <dd className="mt-1 text-xl font-semibold text-amber-300 tabular-nums">
                  {pendingDiff.tasksCount}
                </dd>
              </div>
              <div className="rounded-xl border border-line/70 bg-canvas-soft p-3">
                <dt className="text-xs text-muted">Заданий в расчёте</dt>
                <dd className="mt-1 text-xl font-semibold text-accent tabular-nums">
                  {pendingDiff.draftJobs}
                </dd>
              </div>
              <div className="rounded-xl border border-line/70 bg-canvas-soft p-3">
                <dt className="text-xs text-muted">Вне графика</dt>
                <dd className="mt-1 text-xl font-semibold text-ink tabular-nums">
                  {pendingDiff.excluded}
                </dd>
              </div>
            </dl>
            <p className="text-xs text-muted">
              Выданные наряды сохранятся. Для выпуска новых заданий потребуется отдельное согласование.
            </p>
            {syncError && <Callout tone="danger">{syncError}</Callout>}
            <div className="flex flex-wrap justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="secondary"
                disabled={applying}
                onClick={() => onSynced(pendingDiff.analysisId,pendingDiff.version,pendingDiff.sheet)}
              >
                Только сохранить книгу
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={applying}
                onClick={() => void confirmSync()}
              >
                {applying ? 'Рассчитываем…' : 'Создать черновик'}
              </Button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

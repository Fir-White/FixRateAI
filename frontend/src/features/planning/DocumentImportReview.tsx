import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { request } from '@/shared/api/request';
import { useApiQuery } from '@/shared/lib/useApiQuery';
import { Button, buttonClassName } from '@/shared/ui/Button';
import type { Calendar } from './SourceCalendar';

type ReviewTab = 'all' | 'scheduled' | 'excluded' | 'notes';

interface Props {
  analysisPath: string;
  filename: string;
  version: number;
  createdAt?: string;
  provider?: string;
  createdEquipment?: number;
  onBackToLibrary: () => void;
  onOpenExcel: (row?: number, hint?: string) => void;
  onOpenPlanning: () => void;
}

const num = (n: number) => n.toLocaleString('ru-RU', { maximumFractionDigits: 2 });
const fmtDur = (m?: number) => {
  if (!m) return '—';
  const r = Math.round(m);
  if (r < 60) return `${r} мин`;
  const h = Math.floor(r / 60);
  const rem = r % 60;
  return rem ? `${h} ч ${rem} мин` : `${h} ч`;
};

export function DocumentImportReview({
  analysisPath,
  filename,
  version,
  createdAt,
  provider,
  createdEquipment,
  onBackToLibrary,
  onOpenExcel,
  onOpenPlanning,
}: Props) {
  const query = useApiQuery(
    () => request<{ calendar: Calendar | null }>(`${analysisPath}/source-calendar`),
    [analysisPath],
  );
  const [filter, setFilter] = useState<ReviewTab>('all');
  const [selectedRowKey, setSelectedRowKey] = useState<string>('');
  const [selectedNoteIdx, setSelectedNoteIdx] = useState(0);

  const plan = query.data?.calendar ?? null;

  const allRows = useMemo(() => {
    if (!plan) return [];
    const scheduled = plan.tasks.map(t => {
      const hasNote = plan.review.some(n => n.includes(String(t.row)));
      const pointNames = (t.parts || []).filter(p => p.hours).map(p => p.title);
      return {
        key: `t:${t.row}`,
        row: t.row,
        title: t.title || 'Без названия',
        system: plan.system || 'Инженерная система',
        equipment:
          pointNames.length > 0
            ? pointNames.slice(0, 2).join(', ') + (pointNames.length > 2 ? ` (+${pointNames.length - 2})` : '')
            : t.section || '—',
        kind: t.kind || 'ТО',
        period: t.frequency || '—',
        minutes: t.minutes,
        status: hasNote ? ('review' as const) : ('ready' as const),
        sheet: t.sheet || plan.source || 'Лист 1',
        cell: t.title_cell || `B${t.row}`,
        reason: plan.review.find(n => n.includes(String(t.row))) || '',
        parts: t.parts || [],
        scheduled: true,
      };
    });
    const excluded = plan.excluded.map(e => ({
      key: `e:${e.row}`,
      row: e.row,
      title: e.title || 'Без названия',
      system: plan.system || 'Инженерная система',
      equipment: e.section || '—',
      kind: e.kind || '—',
      period: e.frequency || '—',
      minutes: e.minutes,
      status: 'excluded' as const,
      sheet: e.sheet || plan.source || 'Лист 1',
      cell: e.title_cell || `B${e.row}`,
      reason: e.reason || 'Не включено в календарный график',
      parts: e.parts || [],
      scheduled: false,
    }));
    return [...scheduled, ...excluded];
  }, [plan]);

  const visibleRows = useMemo(() => {
    if (filter === 'scheduled') return allRows.filter(r => r.scheduled);
    if (filter === 'excluded') return allRows.filter(r => !r.scheduled);
    if (filter === 'notes') return allRows.filter(r => r.status === 'review' || !r.scheduled);
    return allRows;
  }, [allRows, filter]);

  const activeRow = useMemo(
    () => visibleRows.find(r => r.key === selectedRowKey) ?? visibleRows[0] ?? null,
    [visibleRows, selectedRowKey],
  );

  const uniqueEquipmentPoints = useMemo(() => {
    if (!plan) return createdEquipment ?? 0;
    const set = new Set<string>();
    for (const t of plan.tasks) {
      for (const p of t.parts || []) {
        if (p.hours && p.title) set.add(p.title.trim().toLowerCase());
      }
    }
    return Math.max(set.size, createdEquipment ?? 0);
  }, [plan, createdEquipment]);

  if (query.status === 'loading' && !plan) {
    return (
      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-6 text-sm text-muted">
        Загружаем результаты разбора документа…
      </div>
    );
  }

  if (!plan) {
    return (
      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-6 space-y-3">
        <p className="text-sm text-muted">Документ ещё обрабатывается или не содержит календарного графика.</p>
        <div className="flex gap-2">
          <Button size="sm" variant="secondary" onClick={() => onOpenExcel()}>
            Открыть исходную таблицу
          </Button>
          <Button size="sm" onClick={onOpenPlanning}>
            Перейти к планированию →
          </Button>
        </div>
      </div>
    );
  }

  const reviewCount = plan.review.length;
  const readyCount = allRows.filter(r => r.status === 'ready').length;
  const processedLabel = createdAt ? new Date(createdAt).toLocaleString('ru-RU') : '';

  return (
    <section aria-label="Разбор документа и импорт" className="space-y-5">
      {/* Stitch Screen 3 Header */}
      <div className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <button
                type="button"
                onClick={onBackToLibrary}
                className="text-muted hover:text-accent transition"
              >
                ← Документы
              </button>
              <span className="text-[#253942]">/</span>
              <h2 className="text-xl font-semibold text-ink">Документ обработан</h2>
              <span
                className={`rounded-md border px-2 py-0.5 text-xs font-medium ${
                  reviewCount > 0
                    ? 'border-[#e5a94c]/35 bg-[#2f2210] text-[#f7d392]'
                    : 'border-[#4fd1a5]/35 bg-[#103228] text-[#9bf0cf]'
                }`}
              >
                {reviewCount > 0 ? 'Требует уточнения' : 'Готово к планированию'}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
              <strong className="font-medium text-ink-soft">{filename}</strong>
              <span>Версия {version}</span>
              {processedLabel && <span>Обработано: {processedLabel}</span>}
              {provider && <span className="text-accent">· {provider === 'gigachat' ? 'GigaChat' : provider}</span>}
              <button
                type="button"
                onClick={() => onOpenExcel()}
                className="font-medium text-accent hover:underline"
              >
                Открыть исходную таблицу ↗
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Link to="/equipment" className={buttonClassName('secondary')}>
              Посмотреть изменения объекта
            </Link>
            <Button onClick={onOpenPlanning}>Перейти к планированию →</Button>
          </div>
        </div>

        {/* Stitch Screen 3 KPI Metric Strip */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-t border-[#1a2a31] pt-4">
          <div className="flex flex-wrap items-baseline gap-x-8 gap-y-3">
            <div>
              <div className="text-xl font-semibold text-ink tabular-nums">1</div>
              <div className="text-xs text-muted">инженерная система</div>
            </div>
            <div>
              <div className="text-xl font-semibold text-ink tabular-nums">{uniqueEquipmentPoints}</div>
              <div className="text-xs text-muted">единиц оборудования</div>
            </div>
            <div>
              <div className="text-xl font-semibold text-ink tabular-nums">{plan.tasks.length}</div>
              <div className="text-xs text-muted">операций в графике</div>
            </div>
            <div>
              <div className="text-xl font-semibold text-ink tabular-nums">{plan.count}</div>
              <div className="text-xs text-muted">выполнений за месяц</div>
            </div>
            <div>
              <div className="text-xl font-semibold text-[#e5a94c] tabular-nums">{reviewCount}</div>
              <div className="text-xs text-[#e5a94c]/90">замечаний для уточнения</div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-4 text-xs tabular-nums">
            <span className="text-[#4fd1a5]">● Готово: {readyCount}</span>
            <span className="text-muted">● Вне графика: {plan.excluded.length}</span>
            <span className="text-[#e5a94c]">● Уточнения: {reviewCount}</span>
          </div>
        </div>
      </div>

      {/* Stitch Screen 3 Split-Pane: Left Operations Table + Right Clarification Inspector */}
      <div className="grid min-w-0 items-start gap-5 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="min-w-0 space-y-3">
          {/* Segmented Filter Bar */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="inline-flex flex-wrap items-center gap-1 rounded-lg border border-[#1a2a31] bg-[#101c22] p-1">
              {([
                ['all', `Все данные (${allRows.length})`],
                ['scheduled', `В графике (${plan.tasks.length})`],
                ['excluded', `Вне графика (${plan.excluded.length})`],
                ['notes', `Уточнения (${reviewCount})`],
              ] as const).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setFilter(key)}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                    filter === key
                      ? key === 'notes'
                        ? 'bg-[#2f2210] text-[#f7d392]'
                        : 'bg-[#1b2d35] text-ink'
                      : 'text-muted hover:text-ink'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            {reviewCount > 0 && (
              <button
                type="button"
                onClick={() => setFilter('notes')}
                className="rounded-lg border border-[#253942] bg-[#142329] px-3 py-1.5 text-xs font-medium text-ink hover:border-accent/50 transition"
              >
                Проверить замечания ({reviewCount})
              </button>
            )}
          </div>

          {/* Stitch Operations Table */}
          <div className="overflow-x-auto rounded-xl border border-[#1a2a31] bg-[#101c22]">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-[#1a2a31] bg-[#142329]/60 text-[11px] font-medium text-muted">
                <tr>
                  <th className="px-4 py-3">Наименование операции</th>
                  <th className="px-3 py-3">Система</th>
                  <th className="px-3 py-3">Оборудование / точки</th>
                  <th className="px-3 py-3">Вид ТО</th>
                  <th className="px-3 py-3">Период</th>
                  <th className="px-3 py-3">Длит.</th>
                  <th className="px-4 py-3">Статус</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1a2a31]">
                {visibleRows.map(row => {
                  const isSel = activeRow?.key === row.key;
                  const badge =
                    row.status === 'ready'
                      ? 'bg-[#103228] text-[#9bf0cf] border-[#4fd1a5]/30'
                      : row.status === 'review'
                      ? 'bg-[#2f2210] text-[#f7d392] border-[#e5a94c]/35'
                      : 'bg-[#142329] text-muted border-[#253942]';
                  const badgeLabel =
                    row.status === 'ready' ? 'Готово' : row.status === 'review' ? 'Требует уточнения' : 'Вне графика';
                  return (
                    <tr
                      key={row.key}
                      onClick={() => setSelectedRowKey(row.key)}
                      className={`cursor-pointer transition ${
                        isSel ? 'bg-[#113834]/45' : 'hover:bg-[#142329]/65'
                      }`}
                    >
                      <td className="max-w-[260px] px-4 py-3 font-medium text-ink">
                        <div className="line-clamp-2">{row.title}</div>
                      </td>
                      <td className="px-3 py-3 text-muted whitespace-nowrap">{row.system.replace(/^Система\s+/i, '')}</td>
                      <td className="max-w-[180px] px-3 py-3 text-ink-soft">
                        <div className="truncate" title={row.equipment}>
                          {row.equipment}
                        </div>
                      </td>
                      <td className="px-3 py-3 font-mono text-ink-soft whitespace-nowrap">{row.kind}</td>
                      <td className="px-3 py-3 text-muted whitespace-nowrap">{row.period}</td>
                      <td className="px-3 py-3 font-mono text-ink whitespace-nowrap tabular-nums">
                        {fmtDur(row.minutes)}
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span className={`inline-flex rounded-md border px-2 py-0.5 text-[11px] font-medium ${badge}`}>
                          {badgeLabel}
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>

        {/* Stitch Screen 3 Right Inspector Panel */}
        <aside className="rounded-xl border border-[#1a2a31] bg-[#101c22] p-5 space-y-4">
          {activeRow ? (
            <>
              <div className="flex items-start justify-between gap-2">
                <div className="space-y-0.5">
                  <div className="text-xs font-medium text-[#e5a94c]">
                    {activeRow.status === 'review' ? 'Требует уточнения' : activeRow.scheduled ? 'Операция в графике' : 'Вне графика'}
                  </div>
                  <h3 className="text-base font-semibold text-ink">{activeRow.title}</h3>
                </div>
                <span className="shrink-0 rounded bg-[#142329] px-2 py-0.5 font-mono text-[11px] text-muted">
                  {activeRow.sheet} · {activeRow.cell}
                </span>
              </div>

              {/* Mini Excel Row Preview (exact Stitch Screen 3 detail) */}
              <div className="rounded-lg border border-[#253942] bg-[#091115] overflow-hidden text-xs">
                <div className="flex items-center justify-between border-b border-[#1a2a31] px-3 py-1.5 text-[11px] text-muted">
                  <span className="truncate">{filename}</span>
                  <span className="font-mono text-accent">Строка {activeRow.row}</span>
                </div>
                <div className="grid grid-cols-3 divide-x divide-[#1a2a31]">
                  <div className="p-2.5">
                    <div className="text-[10px] text-muted">Вид ТО</div>
                    <div className="mt-0.5 font-mono font-semibold text-ink">{activeRow.kind}</div>
                  </div>
                  <div className="p-2.5">
                    <div className="text-[10px] text-muted">Период</div>
                    <div className="mt-0.5 truncate font-medium text-ink">{activeRow.period}</div>
                  </div>
                  <div className={`p-2.5 ${activeRow.status === 'review' ? 'bg-[#2f2210]/70' : ''}`}>
                    <div className="text-[10px] text-muted">Длит.</div>
                    <div className="mt-0.5 font-mono font-semibold text-accent">{fmtDur(activeRow.minutes)}</div>
                  </div>
                </div>
              </div>

              {activeRow.reason && (
                <div className="rounded-lg border border-[#253942] bg-[#142329] p-3.5 space-y-1">
                  <div className="text-xs font-semibold text-ink">Замечание разбора</div>
                  <p className="text-xs leading-relaxed text-ink-soft">{activeRow.reason}</p>
                </div>
              )}

              {activeRow.parts.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-xs font-semibold text-muted">
                    Точки и узлы комплекса ({activeRow.parts.length})
                  </div>
                  <ul className="max-h-44 overflow-y-auto space-y-1 rounded-lg border border-[#1a2a31] bg-[#091115]/60 p-2.5 text-xs text-ink-soft scroll-boundary">
                    {activeRow.parts.map(p => (
                      <li key={p.row} className="flex items-center justify-between gap-2">
                        <span className="truncate">
                          <span className="font-mono text-muted">стр.{p.row}</span> {p.title}
                        </span>
                        {p.hours && <span className="shrink-0 font-mono text-accent">{p.hours} ч</span>}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {reviewCount > 0 && (
                <div className="space-y-2 border-t border-[#1a2a31] pt-3">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-semibold text-[#f7d392]">
                      Замечание {selectedNoteIdx + 1} из {reviewCount}
                    </span>
                    <div className="flex gap-1">
                      <button
                        type="button"
                        onClick={() => setSelectedNoteIdx(i => (i - 1 + reviewCount) % reviewCount)}
                        className="rounded border border-[#253942] px-2 py-0.5 text-muted hover:text-ink"
                      >
                        ←
                      </button>
                      <button
                        type="button"
                        onClick={() => setSelectedNoteIdx(i => (i + 1) % reviewCount)}
                        className="rounded border border-[#253942] px-2 py-0.5 text-muted hover:text-ink"
                      >
                        →
                      </button>
                    </div>
                  </div>
                  <p className="rounded-lg border border-[#e5a94c]/25 bg-[#2f2210]/40 p-3 text-xs leading-relaxed text-ink-soft">
                    {plan.review[selectedNoteIdx]}
                  </p>
                </div>
              )}

              <div className="flex flex-col gap-2 pt-2">
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => onOpenExcel(activeRow.row, activeRow.reason || `Строка ${activeRow.row}: ${activeRow.title}`)}
                >
                  Открыть строку {activeRow.row} в Excel ↗
                </Button>
                <Button size="sm" onClick={onOpenPlanning}>
                  Перейти к планированию ({num(plan.minutes / 60)} ч) →
                </Button>
              </div>
            </>
          ) : (
            <p className="text-xs text-muted">Выберите строку слева, чтобы посмотреть детали разбора и ячейки Excel.</p>
          )}
        </aside>
      </div>
    </section>
  );
}

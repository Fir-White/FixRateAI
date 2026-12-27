export type SiteLoadSource = {
  label: string;
  kind: 'assigned' | 'planned' | 'draft';
  minutes: number;
};

export type SiteLoadDay = {
  date: string;
  current_minutes: number;
  other_schedules_minutes: number;
  assigned_orders_minutes: number;
  draft_minutes: number;
  total_minutes: number;
  capacity_minutes: number;
  total_pct: number;
  overloaded: boolean;
  sources: SiteLoadSource[];
};

export type SiteLoadSummary = {
  active_schedule_count: number;
  show_total_row: boolean;
  days: SiteLoadDay[];
};

function formatDayTooltip(day: SiteLoadDay): string {
  const lines = [
    `Общая загрузка: ${day.total_pct}% (${day.total_minutes} из ${day.capacity_minutes} мин фонда)`,
    `• Текущий график: ${day.current_minutes} мин`,
  ];
  if (day.assigned_orders_minutes > 0) lines.push(`• Выданные наряды: ${day.assigned_orders_minutes} мин`);
  if (day.other_schedules_minutes > 0) lines.push(`• Другие графики: ${day.other_schedules_minutes} мин`);
  if (day.draft_minutes > 0) lines.push(`• Черновики (справочно): ${day.draft_minutes} мин`);
  if (day.overloaded) lines.push('⚠ Превышен дневной фонд смены (>100%)');
  return lines.join('\n');
}

export function SiteLoadFooterRow({
  siteLoad,
  selected,
  onSelectDay,
}: {
  siteLoad?: SiteLoadSummary | null;
  selected: number;
  onSelectDay: (dayNum: number) => void;
}) {
  if (!siteLoad || !siteLoad.show_total_row || !siteLoad.days.length) return null;

  return (
    <tr className="border-t border-line/80 bg-surface/90" data-testid="site-total-load-row">
      <td className="sticky left-0 z-10 border-r border-line/70 bg-surface px-3.5 py-2 text-xs font-semibold text-ink">
        <div>Общая загрузка по всем графикам</div>
        <div className="text-[10px] font-normal text-muted">
          Активных источников: {siteLoad.active_schedule_count}
        </div>
      </td>
      {siteLoad.days.map((d, i) => {
        const dayNum = i + 1;
        const pct = d.total_pct;
        const isSel = selected === dayNum;
        const tone = d.overloaded || pct > 100
          ? 'text-danger bg-danger/15'
          : pct > 85
            ? 'text-warning bg-warning/12'
            : 'text-accent';
        return (
          <td
            key={d.date}
            title={formatDayTooltip(d)}
            onClick={() => onSelectDay(dayNum)}
            className={`cursor-pointer border-r border-line/40 px-0.5 py-2 text-center font-mono text-[11px] font-bold tabular-nums ${tone} ${
              isSel ? 'ring-1 ring-inset ring-accent' : ''
            }`}
          >
            {pct}%
          </td>
        );
      })}
    </tr>
  );
}

export function SiteLoadDayBreakdown({
  day,
  show,
}: {
  day?: SiteLoadDay | null;
  show: boolean;
}) {
  if (!show || !day) return null;
  const hasExtra = day.assigned_orders_minutes > 0 || day.other_schedules_minutes > 0 || day.draft_minutes > 0;
  if (!hasExtra && !day.overloaded) return null;

  return (
    <div
      className={`rounded-xl border p-3 text-xs space-y-1.5 ${
        day.overloaded
          ? 'border-danger/45 bg-danger/10 text-rose-100'
          : 'border-line/70 bg-canvas-soft/60 text-ink-soft'
      }`}
    >
      <div className="flex items-center justify-between gap-2">
        <strong className={day.overloaded ? 'text-danger' : 'text-ink'}>
          Общая загрузка за смену: {day.total_pct}%
        </strong>
        <span className="font-mono text-[11px] text-muted">
          {day.total_minutes} / {day.capacity_minutes} мин
        </span>
      </div>
      {day.overloaded && (
        <p className="text-danger font-medium">
          Превышен дневной фонд ТО по всем графикам ({day.total_pct}%).
        </p>
      )}
      <ul className="space-y-0.5 text-[11px]">
        <li>Текущий график: <strong className="text-ink">{day.current_minutes} мин</strong></li>
        {day.assigned_orders_minutes > 0 && (
          <li>Выданные наряды (другие графики / ручные): <strong className="text-ink">{day.assigned_orders_minutes} мин</strong></li>
        )}
        {day.other_schedules_minutes > 0 && (
          <li>Другие активные графики (план): <strong className="text-ink">{day.other_schedules_minutes} мин</strong></li>
        )}
        {day.draft_minutes > 0 && (
          <li>Черновики других графиков (справочно): <strong className="text-muted">{day.draft_minutes} мин</strong></li>
        )}
      </ul>
      {day.sources.length > 0 && (
        <div className="border-t border-line/50 pt-1.5 space-y-0.5 text-[11px] text-muted">
          {day.sources.slice(0, 5).map((src, idx) => (
            <div key={`${src.label}-${idx}`} className="flex justify-between gap-2">
              <span className="truncate">{src.label}</span>
              <span className="shrink-0 font-mono text-ink-soft">{src.minutes} мин</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

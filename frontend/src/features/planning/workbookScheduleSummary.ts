export type ScheduleSummary = {
  headerRowIdx: number;
  dayCols: Record<number, string>;
  colToDay: Record<string, number>;
  hoursCol: string | null;
  kindCol: string | null;
  dayTotals: Record<number, number>;
  dayCounts: Record<number, number>;
};

const serviceKeys = new Set(['key', 'number', 'displayNumber', 'locked', 'revision', 'removable', 'source']);

/** Derive the day grid summary from already visible rows of the schedule sheet. */
export function summarizeSchedule(rows: Record<string, unknown>[]): ScheduleSummary | null {
  let headerRowIdx = -1;
  let dayCols: Record<number, string> = {};
  for (let i = 0; i < Math.min(15, rows.length); i++) {
    const row = rows[i];
    const map: Record<number, string> = {};
    for (const [key, raw] of Object.entries(row)) {
      if (serviceKeys.has(key)) continue;
      const value = String(raw ?? '').trim();
      if (!/^\d{1,2}$/.test(value)) continue;
      const day = Number(value);
      if (day >= 1 && day <= 31 && !map[day]) map[day] = key;
    }
    if (Object.keys(map).length >= 20) {
      headerRowIdx = i;
      dayCols = map;
      break;
    }
  }
  if (headerRowIdx < 0) return null;
  let hoursCol: string | null = null;
  let kindCol: string | null = null;
  for (let i = 0; i <= Math.min(headerRowIdx + 1, rows.length - 1); i++) {
    const row = rows[i];
    for (const [key, raw] of Object.entries(row)) {
      if (serviceKeys.has(key)) continue;
      const text = String(raw ?? '').trim().toLowerCase();
      if (!hoursCol && (text.includes('нормо') || text.includes('время') || text.includes('часы') || text.includes('длительн'))) {
        hoursCol = key;
      }
      if (!kindCol && (text.includes('вид то') || text === 'то')) kindCol = key;
    }
  }
  const colToDay: Record<string, number> = {};
  for (const [day, col] of Object.entries(dayCols)) colToDay[col] = Number(day);
  const dayTotals: Record<number, number> = {};
  const dayCounts: Record<number, number> = {};
  for (const day of Object.keys(dayCols)) {
    dayTotals[Number(day)] = 0;
    dayCounts[Number(day)] = 0;
  }
  for (let i = headerRowIdx + 1; i < rows.length; i++) {
    const row = rows[i];
    const rawHours = hoursCol ? String(row[hoursCol] ?? '').trim().replace(',', '.') : '';
    const hours = Number(rawHours);
    const validHours = Number.isFinite(hours) && hours > 0 ? hours : 0;
    for (const [day, col] of Object.entries(dayCols)) {
      if (!String(row[col] ?? '').trim()) continue;
      dayCounts[Number(day)] = (dayCounts[Number(day)] ?? 0) + 1;
      dayTotals[Number(day)] = (dayTotals[Number(day)] ?? 0) + validHours;
    }
  }
  return { headerRowIdx, dayCols, colToDay, hoursCol, kindCol, dayTotals, dayCounts };
}

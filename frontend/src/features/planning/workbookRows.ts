import type { SaveWorkbookCells, WorkbookSheetRow } from '@/shared/api/workbooks';

export type DraftValues = Record<string, string>;
export type DraftAddedRow = { key: string; values: DraftValues; before?: number };
export type InsertBlock = { before_row: number; values: DraftValues[] };
export type WorkbookEdits = Record<number, SaveWorkbookCells['edits'][number]>;
export type DraftPlacement<T> =
  | { kind: 'base'; row: T; displayNumber: number }
  | { kind: 'pending'; row: DraftAddedRow; displayNumber: number };
type DraftRow = { key: string; number: number | null; locked: string[]; revision: string | null;
  source?: WorkbookSheetRow } & Record<string, unknown>;
type DraftColumn<T> = { key: string; editable?: boolean | ((row: T) => boolean) | null };

const cleanValues = (row: DraftAddedRow) =>
  Object.fromEntries(Object.entries(row.values).filter(([, value]) => value.trim()));

export function updateExistingCell(edits: WorkbookEdits, row: Pick<DraftRow, 'number' | 'revision' | 'source'>,
  column: string, value: string): WorkbookEdits {
  if (row.number === null || !row.source) return edits;
  const number = row.number;
  const values = { ...edits[number]?.values, [column]: value };
  if (value === (row.source.values[column] ?? '')) delete values[column];
  const next = { ...edits };
  if (Object.keys(values).length) next[number] = {
    row: number, values, registry_revision: edits[number]?.registry_revision ?? row.revision,
  };
  else delete next[number];
  return next;
}

export function updateAddedCell(added: DraftAddedRow[], row: { key: string }, column: string, value: string) {
  return added.map(item => item.key === row.key ? { ...item, values: { ...item.values, [column]: value } } : item);
}

export function insertDraftRow(added: DraftAddedRow[], row: { key: string; number: number | null },
  mode: 'before' | 'after', canAdd: boolean,
  merges?: readonly (readonly [number, number, number, number])[]):
  { added: DraftAddedRow[]; key: string } | { error: string } {
  if (!canAdd || added.length >= 100) return { error: 'За один раз можно добавить не более 100 строк.' };
  let before: number | undefined;
  if (row.number === null) {
    const item = added.find(entry => entry.key === row.key);
    if (!item) return { error: 'Строка черновика не найдена.' };
    before = item.before;
  } else {
    const anchor = row.number + (mode === 'after' ? 1 : 0);
    if (anchor > 1048576) return { error: 'На листе больше нет места для новых строк.' };
    if (merges?.some(([, top, , bottom]) => top < anchor && anchor <= bottom)) {
      return { error: 'Нельзя вставить строку внутрь объединённых ячеек.' };
    }
    before = anchor;
  }
  const key = crypto.randomUUID();
  const next: DraftAddedRow = before === undefined ? { key, values: {} } : { key, values: {}, before };
  const index = added.findIndex(item => item.key === row.key);
  if (index >= 0) {
    const at = mode === 'before' ? index : index + 1;
    return { added: [...added.slice(0, at), next, ...added.slice(at)], key };
  }
  if (before === undefined) return { added: [...added, next], key };
  const at = added.findIndex(item => item.before === undefined || item.before > before);
  const position = at < 0 ? added.length : at;
  return { added: [...added.slice(0, position), next, ...added.slice(position)], key };
}

export function clearDraftCells<T extends DraftRow>(rows: readonly T[], columns: readonly DraftColumn<T>[],
  box: { top: number; bottom: number; left: number; right: number }, edits: WorkbookEdits, added: DraftAddedRow[]) {
  let nextEdits = edits, nextAdded = added, changed = false;
  for (let rowIdx = box.top; rowIdx <= box.bottom; rowIdx++) {
    const row = rows[rowIdx];
    if (!row) continue;
    for (let idx = box.left; idx <= box.right; idx++) {
      const column = columns[idx - 1];
      if (!column) continue;
      const allowed = (typeof column.editable === 'function' ? column.editable(row) : !!column.editable)
        && !row.locked.includes(column.key);
      if (!allowed) return { edits: nextEdits, added: nextAdded, changed, blocked: true };
      if (String(row[column.key] ?? '') === '') continue;
      changed = true;
      if (row.number === null) nextAdded = nextAdded.map(item => item.key === row.key
        ? { ...item, values: { ...item.values, [column.key]: '' } } : item);
      else nextEdits = updateExistingCell(nextEdits, row, column.key, '');
    }
  }
  return { edits: nextEdits, added: nextAdded, changed, blocked: false };
}

/** Group pending rows by their insertion anchor; appended rows stay at the end. */
export function splitDraftRows(added: DraftAddedRow[]) {
  const grouped = new Map<number, DraftValues[]>();
  const order: number[] = [];
  const appended: DraftValues[] = [];
  for (const row of added) {
    const values = cleanValues(row);
    if (row.before === undefined) {
      appended.push(values);
      continue;
    }
    if (!grouped.has(row.before)) {
      grouped.set(row.before, []);
      order.push(row.before);
    }
    grouped.get(row.before)!.push(values);
  }
  const inserts: InsertBlock[] = order.map(before_row => ({ before_row, values: grouped.get(before_row)! }));
  return { inserts, appended };
}

/** Place inserted draft rows before their anchor row and number them in future order. */
export function arrangeDraftRows<T extends { number: number | null }>(base: T[], added: DraftAddedRow[]): DraftPlacement<T>[] {
  const inserted = added
    .map((row, index) => ({ row, index }))
    .filter(entry => entry.row.before !== undefined)
    .sort((left, right) => (left.row.before! - right.row.before!) || (left.index - right.index));
  const pending = inserted.map((entry, position) => ({ row: entry.row, number: entry.row.before! + position }));
  const placements: DraftPlacement<T>[] = [];
  let cursor = 0;
  for (const row of base) {
    if (row.number !== null) {
      const number = row.number;
      while (cursor < pending.length && pending[cursor].row.before! <= number) {
        placements.push({ kind: 'pending', row: pending[cursor].row, displayNumber: pending[cursor].number });
        cursor++;
      }
      const shift = pending.filter(entry => entry.row.before! <= number).length;
      placements.push({ kind: 'base', row, displayNumber: number + shift });
    } else {
      placements.push({ kind: 'base', row, displayNumber: 0 });
    }
  }
  while (cursor < pending.length) {
    placements.push({ kind: 'pending', row: pending[cursor].row, displayNumber: pending[cursor].number });
    cursor++;
  }
  let next = placements.reduce((maximum, item) => Math.max(maximum, item.displayNumber), 0);
  for (const row of added.filter(entry => entry.before === undefined)) {
    next += 1;
    placements.push({ kind: 'pending', row, displayNumber: next });
  }
  return placements;
}

export function insertRowShortcut(event: Pick<KeyboardEvent, 'key' | 'code' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>) {
  const modifier = event.ctrlKey || event.metaKey;
  if (!modifier && !event.altKey && !event.shiftKey && event.key === 'Insert') return 'after' as const;
  if (modifier && event.shiftKey && !event.altKey
    && (event.key === '+' || event.key === '=' || event.code === 'NumpadAdd' || event.code === 'Equal')) return 'before' as const;
  return null;
}

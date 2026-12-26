export type WorkbookKeyLike = Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>;
export type WorkbookPosition = { rowIdx: number; idx: number };
export type WorkbookNavigation = { position: WorkbookPosition; extend: boolean };

export const DATA_COLUMN_START = 1;

export const WORKBOOK_SHORTCUT_GROUPS: { title: string; items: [keys: string, action: string][] }[] = [
  {
    title: 'Навигация и выделение',
    items: [
      ['Стрелки', 'Перемещение по ячейкам'],
      ['Ctrl + стрелки', 'К краю листа (вверх / вниз / влево / вправо)'],
      ['Shift + стрелки', 'Выделить диапазон'],
      ['Home / End', 'Начало или конец строки'],
      ['Ctrl + Home / End', 'Первая или последняя ячейка листа'],
      ['PageUp / PageDown', 'Вверх или вниз на экран'],
      ['Shift + PageUp / PageDown', 'Выделить диапазон на экран'],
      ['Enter / Shift + Enter', 'Перейти на строку ниже или выше'],
      ['Tab / Shift + Tab', 'Перейти вправо или влево'],
      ['Ctrl + A', 'Выделить весь лист'],
      ['Shift + Space', 'Выделить строку'],
      ['Ctrl + Space', 'Выделить столбец'],
      ['Ctrl + PageUp / PageDown', 'Предыдущий или следующий лист'],
      ['Esc', 'Снять выделение, закрыть меню или выйти из полноэкранного режима'],
    ],
  },
  {
    title: 'Редактирование и буфер',
    items: [
      ['F2 или двойной клик', 'Редактировать активную ячейку'],
      ['Ввод текста', 'Начать ввод значения в ячейку'],
      ['Ctrl + C / Ctrl + V', 'Копировать и вставить (включая TSV из Excel)'],
      ['Ctrl + X', 'Вырезать выделенные ячейки'],
      ['Delete / Backspace', 'Очистить выделенные ячейки'],
      ['Ctrl + Z', 'Отменить последнее действие'],
      ['Ctrl + Y / Ctrl + Shift + Z', 'Повторить действие'],
      ['Shift + F10 / Меню', 'Открыть контекстное меню ячейки'],
      ['Ctrl + клик', 'Добавить ещё одну область к выделению'],
    ],
  },
  {
    title: 'Строки, поиск и файл',
    items: [
      ['Insert', 'Вставить пустую строку ниже текущей'],
      ['Ctrl + Shift + +', 'Вставить пустую строку выше текущей'],
      ['Ctrl + F', 'Поиск по книге'],
      ['F3 / Shift + F3', 'Следующее или предыдущее совпадение поиска'],
      ['Ctrl + S', 'Сохранить новую версию книги'],
      ['?', 'Открыть эту справку по горячим клавишам'],
    ],
  },
];

export const WORKBOOK_SHORTCUTS = WORKBOOK_SHORTCUT_GROUPS.flatMap(group => group.items);

/** Stable letter shortcut across Latin/Cyrillic keyboard layouts (Ctrl/⌘ + key). */
export function shortcutLetter(event: Pick<KeyboardEvent, 'code' | 'key'>): string {
  const code = /^Key([A-Z])$/.exec(event.code ?? '');
  if (code) return code[1].toLowerCase();
  return event.key.length === 1 ? event.key.toLowerCase() : '';
}

export function clampGridPosition(rowIdx: number, idx: number, rowCount: number, columnCount: number): WorkbookPosition {  const lastRow = Math.max(0, rowCount - 1);
  const lastColumn = Math.max(DATA_COLUMN_START, columnCount - 1);
  return {
    rowIdx: Math.max(0, Math.min(lastRow, Math.round(rowIdx))),
    idx: Math.max(DATA_COLUMN_START, Math.min(lastColumn, Math.round(idx))),
  };
}

/** Return a custom navigation target; null means the grid's native navigation handles the key. */
export function gridNavigation(
  event: WorkbookKeyLike,
  position: WorkbookPosition,
  rowCount: number,
  columnCount: number,
  pageRows = 15,
): WorkbookNavigation | null {
  if (event.altKey || rowCount <= 0 || columnCount <= 1) return null;
  const primary = event.ctrlKey || event.metaKey;
  const { rowIdx, idx } = clampGridPosition(position.rowIdx, position.idx, rowCount, columnCount);
  const lastRow = Math.max(0, rowCount - 1);
  const lastColumn = Math.max(DATA_COLUMN_START, columnCount - 1);
  const target = (row: number, column: number, extend: boolean) => ({
    position: clampGridPosition(row, column, rowCount, columnCount),
    extend,
  });
  if (event.key === 'Enter' && !primary) return target(rowIdx + (event.shiftKey ? -1 : 1), idx, false);
  if (event.key === 'PageUp' || event.key === 'PageDown') {
    if (!event.shiftKey || primary) return null;
    const step = Math.max(1, Math.round(pageRows)) * (event.key === 'PageDown' ? 1 : -1);
    return target(rowIdx + step, idx, true);
  }
  const arrows: Record<string, [number, number]> = {
    ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1],
  };
  const direction = arrows[event.key];
  if (direction) {
    if (primary) {
      const row = direction[0] ? (direction[0] < 0 ? 0 : lastRow) : rowIdx;
      const column = direction[1] ? (direction[1] < 0 ? DATA_COLUMN_START : lastColumn) : idx;
      return target(row, column, event.shiftKey);
    }
    if (event.shiftKey) return target(rowIdx + direction[0], idx + direction[1], true);
    return null;
  }
  if (event.key === 'Home' || event.key === 'End') {
    if (primary) {
      return target(event.key === 'Home' ? 0 : lastRow,
        event.key === 'Home' ? DATA_COLUMN_START : lastColumn, event.shiftKey);
    }
    return target(rowIdx, event.key === 'Home' ? DATA_COLUMN_START : lastColumn, event.shiftKey);
  }
  return null;
}

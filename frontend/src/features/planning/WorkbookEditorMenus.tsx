import { WorkbookControl } from './WorkbookEditorControls';
import type { WorkbookGridRow } from './WorkbookGridParts';
import { WORKBOOK_SHORTCUT_GROUPS } from './workbookHotkeys';

export function WorkbookContextMenu({
  x, y, mayEdit, canPaste, row, canInsert, canPin, onClose, onCopy, onPaste, onOpenRow,
  onInsertBefore, onInsertAfter, onClear, onRemove, onAutofitWidth, onAutofitHeight, onPin,
}: {
  x: number; y: number; mayEdit: boolean; canPaste: boolean; row: WorkbookGridRow | null;
  canInsert: boolean; canPin: boolean;
  onClose: () => void; onCopy: () => void; onPaste: () => void; onOpenRow: () => void;
  onInsertBefore: () => void; onInsertAfter: () => void; onClear: () => void; onRemove: () => void;
  onAutofitWidth: () => void; onAutofitHeight: () => void; onPin: () => void;
}) {
  const run = (action: () => void) => {
    action();
    onClose();
  };
  return <div className="workbook-editor__context" role="group" aria-label="Действия с ячейкой"
    style={{ left: x, top: y }} onPointerDown={event => event.stopPropagation()}>
    <WorkbookControl label="Копировать ячейку" icon="copy" autoFocus onClick={() => run(onCopy)}>Копировать</WorkbookControl>
    {mayEdit && <WorkbookControl label="Вставить в ячейку" icon="paste" disabled={!canPaste}
      onClick={() => run(onPaste)}>Вставить</WorkbookControl>}
    {mayEdit && <>
      <WorkbookControl label="Вставить строку выше" icon="rowUp" shortcut="Ctrl+Shift++"
        disabled={!canInsert} onClick={() => run(onInsertBefore)}>Вставить строку выше</WorkbookControl>
      <WorkbookControl label="Вставить строку ниже" icon="rowDown" shortcut="Insert"
        disabled={!canInsert} onClick={() => run(onInsertAfter)}>Вставить строку ниже</WorkbookControl>
      <WorkbookControl label="Очистить ячейки" icon="minus" shortcut="Delete"
        onClick={() => run(onClear)}>Очистить ячейки</WorkbookControl>
    </>}
    <WorkbookControl label="Открыть поля строки" icon="edit"
      onClick={() => run(onOpenRow)}>Поля строки</WorkbookControl>
    {mayEdit && <WorkbookControl label="Удалить строку" icon="trash" disabled={!row?.removable}
      onClick={() => run(onRemove)}>Удалить строку</WorkbookControl>}
    <WorkbookControl label="Подобрать ширину столбца" icon="table"
      onClick={() => run(onAutofitWidth)}>Подобрать ширину</WorkbookControl>
    <WorkbookControl label="Подобрать высоту строки" icon="table"
      onClick={() => run(onAutofitHeight)}>Подобрать высоту</WorkbookControl>
    {canPin && <WorkbookControl label="Закрепить столбцы до выбранного" icon="pin"
      onClick={() => run(onPin)}>Закрепить столбцы до выбранного</WorkbookControl>}
  </div>;
}

export function WorkbookShortcutsHelp() {
  return <div className="workbook-editor__shortcuts">
    {WORKBOOK_SHORTCUT_GROUPS.map(group => <section key={group.title} className="workbook-editor__shortcuts-group">
      <h3>{group.title}</h3>
      <dl>
        {group.items.map(([keys, action]) => <div key={keys}>
          <dt><kbd>{keys}</kbd></dt>
          <dd>{action}</dd>
        </div>)}
      </dl>
    </section>)}
  </div>;
}

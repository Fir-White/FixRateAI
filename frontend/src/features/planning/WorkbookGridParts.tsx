import { useLayoutEffect, useState, type ChangeEvent, type ReactNode, type RefObject } from 'react';
import type { WorkbookSheet, WorkbookSheetRow } from '@/shared/api/workbooks';
import { Button } from '@/shared/ui/Button';
import { WorkbookControl } from './WorkbookEditorControls';

export type WorkbookGridRow = Record<string, unknown> & {
  key: string; number: number | null; displayNumber?: number; locked: string[];
  revision: string | null; removable: boolean; source?: WorkbookSheetRow;
};

export function rowTitle(row: WorkbookGridRow) {
  return row.number === null ? 'Новая строка' : `Строка ${row.displayNumber ?? row.number}`;
}

export function WorkbookSearchBar({ trigger, input, enabled, onSearch, onClose, children }: {
  trigger: RefObject<HTMLButtonElement | null>; input: RefObject<HTMLInputElement | null>; enabled: boolean;
  onSearch: (value: string) => void; onClose: () => void; children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  useLayoutEffect(() => {
    if (open) input.current?.focus({ preventScroll: true });
  }, [input, open]);
  function close() {
    setOpen(false);
    onClose();
    trigger.current?.focus({ preventScroll: true });
  }
  return <>
    <WorkbookControl ref={trigger} label="Найти в книге" icon="search" shortcut="Ctrl+F" aria-expanded={open}
      disabled={!enabled} onClick={() => { if (open) close(); else setOpen(true); }} />
    {open && <form className="workbook-editor__find workbook-editor__book-search" role="search" onKeyDown={event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        close();
      }
    }} onSubmit={event => {
      event.preventDefault();
      onSearch(text.trim());
    }}>
      <input ref={input} type="search" aria-label="Поиск по книге" maxLength={160}
        placeholder="Значение или формула" value={text} onChange={event => setText(event.target.value)} />
      <WorkbookControl label="Найти" icon="search" type="submit" disabled={!text.trim()} />
      {children}
    </form>}
  </>;
}

export function RowFields({ row, data, canEdit, compact, onChange, onRemove }: {
  row: WorkbookGridRow; data: WorkbookSheet; canEdit: boolean; compact: boolean;
  onChange: (row: WorkbookGridRow, key: string, value: string) => void; onRemove: () => void;
}) {
  const fields = compact ? data.columns : data.columns.filter(column => column.editable && !row.locked.includes(column.key));
  const [chosen, setChosen] = useState('');
  const displayed = fields.length > 16 ? [fields.find(column => column.key === chosen) ?? fields[0]] : fields;
  return <fieldset className={compact ? 'space-y-3' : 'space-y-2 rounded border border-border p-3'} disabled={!compact && !canEdit}>
    <legend className={compact ? 'sr-only' : 'px-2 text-sm font-semibold'}>{rowTitle(row)}</legend>
    {fields.length > 16 && <label className="block text-sm">Колонка
      <select className="ml-2 max-w-60 rounded border border-border p-1" value={displayed[0].key} onChange={event => setChosen(event.target.value)}>
        {fields.map(field => <option key={field.key} value={field.key}>{field.title}</option>)}
      </select>
    </label>}
    <div className="grid gap-2 sm:grid-cols-2">
      {displayed.map(field => {
        const readOnly = !canEdit || !field.editable || row.locked.includes(field.key);
        const props = {
          className: `min-w-0 rounded border border-line bg-surface p-2 ${compact ? 'text-base' : ''}`,
          value: row.source?.formulas?.[field.key] ?? String(row[field.key] ?? ''), readOnly, maxLength: 32767,
          onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => onChange(row, field.key, event.target.value),
        };
        return <label className="grid gap-1 text-sm" key={field.key}>
          {field.title}
          {field.title === 'Пункты регламента' || field.title === 'Инструкция'
            ? <textarea {...props} />
            : <input {...props} />}
        </label>;
      })}
    </div>
    {row.removable && (!compact || canEdit) && <Button variant="ghost" onClick={onRemove}>
      {row.number === null ? 'Убрать новую строку' : 'Удалить строку'}
    </Button>}
  </fieldset>;
}

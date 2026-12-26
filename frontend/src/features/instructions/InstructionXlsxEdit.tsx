import { useEffect, useRef, useState } from "react";
import type { InstructionDetails } from "@/shared/api/technicalInstructions";
import { workbooks, type WorkbookVersion } from "@/shared/api/workbooks";
import type { ServiceConfiguration } from "@/shared/types/management";
import { Button, buttonClassName } from "@/shared/ui/Button";
import { FileInput } from "@/shared/ui/FileInput";
import { FormField, Input } from "@/shared/ui/Form";
import { InstructionXlsxDiff, type XlsxChanges } from "./InstructionXlsxDiff";

type Proposal = { changes: XlsxChanges; effect?: string; apply: () => Promise<void> };

export function InstructionXlsxEdit({ initial, operationId, onSaved, onClose }: {
  initial: InstructionDetails; operationId: string; onSaved: (row: InstructionDetails) => void; onClose: () => void;
}) {
  return <WorkbookChangeForm description="В скачанной книге можно изменить название и текст. Сохранение правок не публикует инструкцию."
    confirmLabel="Подтвердить и сохранить черновик" onClose={onClose} onSaved={onSaved}
    preview={async (book, reason) => {
      const diff = await workbooks.instructionPreview(book.book_id, book.version, reason);
      if (diff.document_id !== initial.document_id || diff.operation_id !== operationId || diff.expected_revision !== initial.revision) {
        throw new Error("Правка относится к другой инструкции или редакции. Используйте XLSX, скачанный из этой карточки.");
      }
      const request_id = crypto.randomUUID();
      return { changes: diff.changes, save: () => workbooks.instructionApply(book.book_id, book.version, {
        reason, preview_digest: diff.preview_digest, request_id,
      }) };
    }}/>;
}

export function OperationXlsxEdit({ equipmentId, bindingId, minDate, onSaved, onClose }: {
  equipmentId: string; bindingId: string; minDate?: string; onSaved: (row: ServiceConfiguration) => void; onClose: () => void;
}) {
  return <WorkbookChangeForm description="В скачанной книге измените только описание операции. Норма и чек-лист останутся прежними."
    download={workbooks.operationDownload(equipmentId, bindingId)} needsDate minDate={minDate}
    confirmLabel="Подтвердить новую версию" onClose={onClose} onSaved={onSaved}
    preview={async (book, reason, effective_from) => {
      const diff = await workbooks.operationPreview(book.book_id, book.version, { reason, effective_from });
      if (diff.equipment_id !== equipmentId || diff.binding_id !== bindingId) {
        throw new Error("Правка относится к другому оборудованию или другой версии регламента. Скачайте XLSX из этой карточки.");
      }
      const request_id = crypto.randomUUID();
      const effect = diff.enabled ? "Будет сохранена новая действующая версия с выбранной даты. Выданные наряды не изменятся."
        : "Будет сохранена новая отключённая версия регламента.";
      return { changes: {instructions: diff.instructions}, effect, save: () => workbooks.operationApply(book.book_id, book.version, {
        reason, effective_from, preview_digest: diff.preview_digest, request_id,
      }) };
    }}/>;
}

function WorkbookChangeForm<T>({ description, download, needsDate, minDate, confirmLabel, preview, onSaved, onClose }: {
  description: string; download?: string; needsDate?: boolean; minDate?: string; confirmLabel: string;
  preview: (book: WorkbookVersion, reason: string, day: string) => Promise<{
    changes: XlsxChanges; effect?: string; save: () => Promise<T>;
  }>;
  onSaved: (row: T) => void; onClose: () => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [reason, setReason] = useState("");
  const [day, setDay] = useState("");
  const [checked, setChecked] = useState<Proposal | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const active = useRef(false);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);

  async function run(action: () => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (failure) {
      if (active.current) setError(failure instanceof Error ? failure.message : "Не удалось обработать правку XLSX.");
    } finally {
      pending.current = false;
      if (active.current) setBusy(false);
    }
  }
  return <form className="space-y-3 rounded-lg border border-line p-4" onSubmit={event => {
    event.preventDefault();
    const trimmed = reason.trim();
    if (pending.current || !file || !trimmed || needsDate && (!day || minDate && day < minDate)) return;
    void run(async () => {
      setChecked(null);
      const book = await workbooks.upload(file);
      if (!active.current) return;
      const {changes, effect, save} = await preview(book, trimmed, day);
      if (active.current) setChecked({ changes, effect, apply: async () => {
        const saved = await save();
        if (active.current) onSaved(saved);
      } });
    });
  }}>
    {download && <a href={download} className={buttonClassName("secondary")}>Скачать XLSX операции</a>}
    <p className="text-sm text-muted">{description}</p>
    <fieldset className="space-y-3" disabled={busy}>
      <FormField label="Книга с правками">
        <FileInput aria-label="Книга с правками" accept=".xlsx" compactFormat="XLSX" required
          onChange={event => { setFile(event.target.files?.[0] ?? null); setChecked(null); }}/>
      </FormField>
      <FormField label="Причина правки">
        <Input value={reason} required maxLength={1000} onChange={event => {setReason(event.target.value); setChecked(null);}}/>
      </FormField>
      {needsDate && <FormField label="Дата вступления в силу">
        <Input type="date" value={day} min={minDate} required onChange={event => {setDay(event.target.value); setChecked(null);}}/>
      </FormField>}
    </fieldset>
    {checked && <InstructionXlsxDiff changes={checked.changes}/>}
    {checked?.effect && <p className="text-sm text-muted">{checked.effect}</p>}
    {busy && <p role="status" className="text-sm">Обрабатываем книгу…</p>}
    {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
    <div className="flex flex-wrap gap-2">
      <Button type="submit" variant="secondary" disabled={busy || !file || !reason.trim() || needsDate && !day}>Показать изменения</Button>
      {checked && <Button disabled={busy} onClick={() => void run(checked.apply)}>{confirmLabel}</Button>}
      <Button disabled={busy} variant="ghost" onClick={onClose}>Закрыть</Button>
    </div>
  </form>;
}

import type { WorkbookInstructionPreview, WorkbookOperationPreview } from "@/shared/api/workbooks";

const FIELD_LABELS = { title: "Название", content: "Текст", instructions: "Описание операции" };
export type XlsxChanges = WorkbookInstructionPreview["changes"] & {instructions?: WorkbookOperationPreview["instructions"]};

export function InstructionXlsxDiff({ changes }: { changes: XlsxChanges }) {
  return <section aria-label="Предпросмотр правки XLSX" className="space-y-3">
    {(["title", "content", "instructions"] as const).map(field => {
      const change = changes[field];
      return change && <div key={field}>
        <h5 className="font-semibold">{FIELD_LABELS[field]}</h5>
        <dl className="grid min-w-0 gap-2 sm:grid-cols-2">
          <div><dt className="text-sm text-muted">Было</dt>
            <dd className="whitespace-pre-wrap text-sm [overflow-wrap:anywhere]">{change.before || "Не заполнено"}</dd></div>
          <div><dt className="text-sm text-muted">Станет</dt>
            <dd className="whitespace-pre-wrap text-sm [overflow-wrap:anywhere]">{change.after}</dd></div>
        </dl>
      </div>;
    })}
  </section>;
}

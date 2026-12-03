import { useState } from "react";
import { technicalInstructions } from "@/shared/api/technicalInstructions";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { Button } from "@/shared/ui/Button";
import { Callout } from "@/shared/ui/Callout";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { InstructionContent } from "./InstructionContent";

export function TaskInstructionPanel({ taskId, taskRevision }: { taskId: string; taskRevision: number }) {
  const [open, setOpen] = useState(false);
  return <details onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer text-sm font-semibold">Утверждённые документы по наряду</summary>
    {open && <TaskDocuments taskId={taskId} taskRevision={taskRevision}/>}
  </details>;
}

function TaskDocuments({ taskId, taskRevision }: { taskId: string; taskRevision: number }) {
  const [selected, setSelected] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  const query = useApiQuery(() => technicalInstructions.forTask(taskId), [taskId, taskRevision, retry], undefined,
    `instructions:task:${taskId}:${taskRevision}`);
  if (query.status === "loading") return <LoadingState label="Загрузка документов наряда"/>;
  if (query.status === "error") return <ErrorState description={query.error} action={<Button onClick={() => setRetry(n => n + 1)}>Повторить</Button>}/>;
  return <div className="mt-3 space-y-3">
    {query.data.warning && <Callout tone="warning">{query.data.warning}</Callout>}
    {query.data.scope === "frozen" && query.data.items.length > 0 && <p className="text-xs text-muted">Редакции, закреплённые за нарядом.</p>}
    <ul className="space-y-2">{query.data.items.map(item => <li key={item.document_id}>
      <Button variant="ghost" onClick={() => setSelected(previous => previous === item.document_id ? null : item.document_id)}
        aria-expanded={selected === item.document_id}>{item.title} · ред. {item.edition_label || item.revision}</Button>
      {selected === item.document_id && <TaskDocument key={`${item.document_id}:${item.revision}`} taskId={taskId}
        documentId={item.document_id} revision={item.revision}/>}
    </li>)}</ul>
  </div>;
}

function TaskDocument({ taskId, documentId, revision }: { taskId: string; documentId: string; revision: number }) {
  const [retry, setRetry] = useState(0);
  const query = useApiQuery(() => technicalInstructions.readForTask(taskId, documentId), [taskId, documentId, revision, retry]);
  if (query.status === "loading") return <LoadingState label="Загрузка текста инструкции"/>;
  if (query.status === "error") return <ErrorState description={query.error} action={<Button onClick={() => setRetry(n => n + 1)}>Повторить</Button>}/>;
  return <InstructionContent parts={query.data.parts} warnings={query.data.warnings}/>;
}

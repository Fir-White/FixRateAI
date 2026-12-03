import { useEffect, useRef, useState } from "react";
import { ApiError } from "@/shared/api/request";
import { technicalInstructions, type StartedInstructionPreview, type TaskInstruction, type TaskInstructionPreview } from "@/shared/api/technicalInstructions";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { Button } from "@/shared/ui/Button";
import { Card } from "@/shared/ui/Card";
import { FormField, Input } from "@/shared/ui/Form";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { InstructionContent } from "./InstructionContent";

type Props = { taskId: string } & (
  { mode?: "assigned"; onSaved: (revision: number) => void } | { mode: "started"; onSaved?: never }
);

export function TaskInstructionChange({ taskId, mode = "assigned", onSaved }: Props) {
  const started = mode === "started";
  const title = started ? "Инструкции начатого наряда" : "Инструкции назначенного наряда";
  const [checked, setChecked] = useState<{ plan: TaskInstructionPreview | StartedInstructionPreview; requestId: string } | null>(null);
  const [selected, setSelected] = useState<{item: TaskInstruction; column: "before"|"after"}|null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [retrying, setRetrying] = useState(false);
  const [sentDigest, setSentDigest] = useState<string | null>(null);
  const pending = useRef(false);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  async function run(action: () => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (failure) {
      if (mounted.current) setError(failure instanceof Error ? failure.message : "Не удалось проверить инструкции.");
    } finally {
      pending.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  async function submit() {
    if (!checked || !reason.trim()) return;
    const { plan, requestId } = checked;
    const command = { expected_revision: plan.expected_revision, preview_digest: plan.preview_digest,
      request_id: requestId, reason: reason.trim() };
    if ("execution_id" in plan) {
      try {
        await technicalInstructions.proposeStartedChange(taskId, { ...command, execution_id: plan.execution_id });
      } catch (failure) {
        if (!mounted.current) return;
        if (failure instanceof ApiError && [401, 403, 404, 409].includes(failure.status)) {
          setChecked(null);
          setSelected(null);
          setRetrying(false);
          if (failure.status === 409) {
            setError(`${failure.message} Сверьте редакции заново.`);
            return;
          }
        } else {
          // After an uncertain response retry exactly the same command.
          setRetrying(true);
        }
        throw failure;
      }
      if (mounted.current) {
        setSentDigest(plan.preview_digest);
        setRetrying(false);
        setReason("");
      }
    } else {
      const row = await technicalInstructions.confirmTaskChange(taskId, command);
      if (mounted.current) onSaved?.(row.revision);
    }
  }

  const sent = !!checked && checked.plan.preview_digest === sentDigest;
  return <Card role="region" aria-label={title} className="min-w-0 space-y-3 p-5">
    <h2 className="font-semibold">{title}</h2>
    <Button variant="secondary" disabled={busy || retrying} onClick={() => void run(async () => {
      setChecked(null);
      setSelected(null);
      const plan = await (started ? technicalInstructions.previewStartedChange(taskId) : technicalInstructions.previewTaskChange(taskId));
      if (mounted.current) setChecked({ plan, requestId: crypto.randomUUID() });
    })}>{checked ? "Перечитать редакции" : "Сверить редакции инструкций"}</Button>
    {checked && <div className="grid min-w-0 gap-3 sm:grid-cols-2">
      {(["before", "after"] as const).map(column => <section key={column} className="min-w-0">
        <h3 className="text-sm font-semibold">{column === "before" ? "Было" :
          started ? "Предлагаемые редакции" : "Станет после подтверждения"}</h3>
        {!checked.plan[column].length ? <p className="text-sm text-muted">Нет утверждённых документов.</p> :
          <ul className="space-y-1">{checked.plan[column].map(item => {
            const open = selected?.column === column && selected.item.document_id === item.document_id;
            return <li key={item.document_id} className="min-w-0">
              <Button variant="ghost" className="h-auto min-h-9 max-w-full whitespace-normal text-left [overflow-wrap:anywhere]"
                aria-expanded={open} onClick={() => setSelected(open ? null : {item, column})}>
                {item.title} · ред. {item.revision}
              </Button>
            </li>;
          })}</ul>}
      </section>)}
    </div>}
    {selected && <InstructionRevision key={`${selected.item.document_id}:${selected.item.revision}`} item={selected.item}/>}
    {sent ? <p role="status" className="text-sm">Предложение отправлено автору черновика. До его согласия действуют прежние инструкции.</p>
      : checked && (checked.plan.can_apply ? <>
      <p className="text-sm text-muted">{started
        ? "Автор черновика получит уведомление. Инструкции изменятся только после его согласия."
        : "До подтверждения исполнитель видит прежние документы. После записи он получит уведомление."}</p>
      <FormField label={started ? "Основание изменения" : "Основание замены"}>
        <Input value={reason} onChange={event => setReason(event.target.value)} maxLength={1000} required disabled={busy || retrying}/>
      </FormField>
      <Button disabled={busy || !reason.trim()} onClick={() => void run(submit)}>
        {retrying ? "Повторить отправку" : started ? "Отправить предложение" : "Подтвердить замену инструкций"}
      </Button>
    </> : <p className="text-sm text-muted">Закреплённые инструкции уже совпадают с актуальными.</p>)}
    {busy && !sent && <p role="status" className="text-sm">Обрабатываем запрос…</p>}
    {error && <p role="alert" className="text-sm text-rose-300">{error}</p>}
  </Card>;
}

function InstructionRevision({ item }: { item: TaskInstruction }) {
  const query = useApiQuery(() => technicalInstructions.read(item.document_id, item.revision),
    [item.document_id, item.revision]);
  if (query.status === "loading") return <LoadingState label="Загрузка редакции инструкции"/>;
  if (query.status === "error") return <ErrorState description={query.error}/>;
  return <div className="min-w-0 rounded-lg border border-line p-3">
    <h3 className="font-semibold">{item.title} · редакция {item.revision}</h3>
    <InstructionContent parts={query.data.parts} warnings={query.data.warnings}/>
  </div>;
}

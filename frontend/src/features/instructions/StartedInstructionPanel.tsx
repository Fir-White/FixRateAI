import { useId, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { technicalInstructions, type ProposalSide, type StartedInstructionProposal, type TaskInstruction } from "@/shared/api/technicalInstructions";
import { ApiError } from "@/shared/api/request";
import { useApiQuery } from "@/shared/lib/useApiQuery";
import { Button } from "@/shared/ui/Button";
import { ErrorState, LoadingState } from "@/shared/ui/States";
import { InstructionContent } from "./InstructionContent";

type Scope = { taskId: string; revision: number; executionId: string };
type PanelProps = Scope & {
  editable: boolean;
  busy: boolean;
  confirmationBlocked?: string;
  onConfirm: (proposal: StartedInstructionProposal) => Promise<void>;
};
const statusLabel = { pending: "Ожидает согласия", stale: "Устарело", confirmed: "Подтверждено" };

export function StartedInstructionPanel(props: PanelProps) {
  const [params, setParams] = useSearchParams();
  const proposalId = params.get("instruction_proposal");
  const [open, setOpen] = useState(false);
  const listId = useId();
  const select = (id: string | null) => {
    setOpen(true);
    const next = new URLSearchParams(params);
    if (id) next.set("instruction_proposal", id);
    else next.delete("instruction_proposal");
    setParams(next, {preventScrollReset: true});
  };
  if (!props.editable && !proposalId) return null;
  return <section className="execution-section space-y-3" aria-label="Предложения по инструкциям">
    {proposalId ? <Button variant="ghost" onClick={() => select(null)}>К списку предложений</Button>
      : <Button variant="secondary" aria-expanded={open} aria-controls={listId} onClick={() => setOpen(value => !value)}>Предложения по инструкциям</Button>}
    <div id={listId}>
      {(open || proposalId) && <Proposals {...props} proposalId={proposalId} select={select}/>}
    </div>
  </section>;
}

function Proposals({ taskId, revision, proposalId, select, ...props }: PanelProps & {
  proposalId: string | null; select: (id: string) => void;
}) {
  const [retry, setRetry] = useState(0);
  const query = useApiQuery(() => technicalInstructions.startedProposals(taskId, proposalId), [taskId, revision, proposalId, retry]);
  if (query.status === "loading") return <LoadingState label="Загрузка предложений"/>;
  if (query.status === "error") return <ErrorState description={query.error} action={<Button onClick={() => setRetry(n => n + 1)}>Повторить</Button>}/>;
  if (proposalId) {
    const proposal = query.data.items.find(item => item.proposal_id === proposalId && item.task_id === taskId);
    return proposal ? <Comparison key={proposalId} {...props} taskId={taskId} revision={revision} proposal={proposal}/>
      : <p role="status" className="text-sm">Предложение недоступно.</p>;
  }
  return <div className="space-y-3">
    <Button variant="ghost" size="sm" onClick={() => setRetry(n => n + 1)}>Обновить предложения</Button>
    {!query.data.items.length && <p className="text-sm text-muted">Предложений пока нет.</p>}
    <ul className="space-y-2">{query.data.items.map(item => <li key={item.proposal_id} className="space-y-1">
      <p className="text-sm [overflow-wrap:anywhere]">{item.reason}</p>
      <Button variant="secondary" onClick={() => select(item.proposal_id)}>
        Сравнить редакции · {statusLabel[item.status]}
      </Button>
    </li>)}</ul>
  </div>;
}

function Comparison({ taskId, executionId, revision, editable, busy, confirmationBlocked, onConfirm, proposal }: PanelProps & {proposal: StartedInstructionProposal}) {
  const [reviewed, setReviewed] = useState(false);
  const [blocked, setBlocked] = useState(false);
  const [error, setError] = useState("");
  const current = editable && proposal.execution_id === executionId && proposal.expected_revision === revision;
  const pending = proposal.status === "pending" && current;
  async function confirm() {
    if (!pending || !reviewed || blocked || busy || confirmationBlocked) return;
    setError("");
    try { await onConfirm(proposal); }
    catch (failure) {
      if (failure instanceof ApiError && failure.status === 409) {
        setBlocked(true);
        setError("Предложение устарело. Инструкции не заменены, введённые поля остались в редакторе.");
      } else {
        setError(failure instanceof Error ? failure.message : "Не удалось подтвердить предложение.");
      }
    }
  }
  return <div className="space-y-3" role="region" aria-label="Сравнение редакций">
    <h2 className="font-semibold">Сравнение редакций</h2>
    <p className="text-sm [overflow-wrap:anywhere]">Основание: {proposal.reason}</p>
    <div className="grid min-w-0 gap-4 sm:grid-cols-2">
      {(["before", "after"] as const).map(side =>
        <RevisionColumn key={side} side={side} taskId={taskId} proposalId={proposal.proposal_id} items={proposal[side]}/>)}
    </div>
    {proposal.status === "confirmed" ? <p role="status">Новые инструкции подтверждены. Черновик не изменён.</p>
      : pending ? <>
        <p className="text-sm text-muted">До согласия действует прежний набор. Согласие не сохраняет и не сдаёт отчёт.</p>
        {confirmationBlocked && <p role="status" className="text-sm text-muted">{confirmationBlocked}</p>}
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" checked={reviewed} disabled={busy || blocked || Boolean(confirmationBlocked)} onChange={event => setReviewed(event.target.checked)}/>
          Я сверил действующие и предлагаемые редакции
        </label>
        <Button disabled={!reviewed || busy || blocked || Boolean(confirmationBlocked)} onClick={() => void confirm()}>Подтвердить предложение</Button>
      </> : <p role="status" className="text-sm">Предложение устарело или относится к другой попытке. Подтверждение недоступно.</p>}
    {error && <p role="alert" className="text-sm [overflow-wrap:anywhere]">{error}</p>}
  </div>;
}

function RevisionColumn({ side, taskId, proposalId, items }: {
  side: ProposalSide; taskId: string; proposalId: string; items: TaskInstruction[];
}) {
  const [selected, setSelected] = useState<TaskInstruction | null>(null);
  return <section className="min-w-0 space-y-2">
    <h3 className="text-sm font-semibold">{side === "before" ? "Действовало до предложения" : "Предложенные редакции"}</h3>
    {!items.length && <p className="text-sm text-muted">Нет утверждённых документов.</p>}
    <ul className="space-y-1">{items.map(item => <li key={item.document_id}>
      <Button variant="ghost" className="h-auto min-h-11 max-w-full whitespace-normal text-left [overflow-wrap:anywhere]"
        aria-expanded={item === selected} onClick={() => setSelected(item === selected ? null : item)}>
        {item.title} · ред. {item.revision}
      </Button>
    </li>)}</ul>
    {selected && <RevisionText key={`${selected.document_id}:${selected.revision}`} side={side}
      taskId={taskId} proposalId={proposalId} item={selected}/>}
  </section>;
}

function RevisionText({ side, taskId, proposalId, item }: {
  side: ProposalSide; taskId: string; proposalId: string; item: TaskInstruction;
}) {
  const [retry, setRetry] = useState(0);
  const { document_id, revision } = item;
  const query = useApiQuery(async () => {
    const text = await technicalInstructions.readProposalDocument(taskId, proposalId, side, document_id);
    if (text.document_id !== document_id || text.revision !== revision) throw new Error("Сервер вернул другую редакцию.");
    return text;
  }, [taskId, proposalId, side, document_id, revision, retry]);
  if (query.status === "loading") return <LoadingState label="Загрузка текста редакции"/>;
  if (query.status === "error") return <ErrorState description={query.error} action={<Button onClick={() => setRetry(n => n + 1)}>Повторить</Button>}/>;
  return <div className="min-w-0 rounded-lg border border-line p-3 [overflow-wrap:anywhere]">
    <InstructionContent parts={query.data.parts} warnings={query.data.warnings}/>
  </div>;
}

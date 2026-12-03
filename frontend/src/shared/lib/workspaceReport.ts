import type { TaskBundle } from "@/shared/api/maintenance";
import type { ActualExecution, MaintenanceTask, Reading, SessionProfile } from "@/shared/types/domain";

export interface WorkspaceReportTarget { taskId: string; revision: number; executionId: string }
export interface WorkspaceReportText {
  narrative: string; answers: Record<string, string | null>; actual: ActualExecution | null; readings: Reading[];
}
export interface WorkspaceLocalPhoto { id: string; itemId: string; phase: string; viewKey: string; actKind?: string }
type CachedTask = Pick<MaintenanceTask, "id" | "revision" | "title" | "equipmentName"> &
  Partial<Omit<MaintenanceTask, "id" | "revision" | "title" | "equipmentName" | "state">> & { state: string };
type CachedCheck = Pick<NonNullable<TaskBundle["execution"]>["checklist"][number], "id" | "text"> &
  Partial<Omit<NonNullable<TaskBundle["execution"]>["checklist"][number], "id" | "text" | "answerKind">> & { answerKind?: string };
interface CachedExecution {
  id: string; attemptNumber: number; state: string; narrative?: string; checklist: CachedCheck[];
  actual?: ActualExecution; readings?: Reading[];
  photos: { id: string; phase: string; viewKey: string; checklistItemId: string }[];
  acts?: NonNullable<TaskBundle["execution"]>["acts"];
}
export interface WorkspaceReportEntry {
  task: CachedTask;
  cameraPending?: boolean;
  execution?: CachedExecution | null;
  allowedActions?: TaskBundle["allowedActions"];
  draft?: Partial<WorkspaceReportText> & { baseRevision: number; executionId?: string; photos?: WorkspaceLocalPhoto[];
    queued?: boolean; problem?: string; locked?: boolean };
}

export function workspaceReportTask(task: CachedTask, userId: string, executionId?: string): MaintenanceTask {
  return {
    ...task, state: task.state as MaintenanceTask["state"], code: task.code ?? "", equipmentId: task.equipmentId ?? null,
    operationCode: task.operationCode ?? "", maintenanceType: task.maintenanceType ?? null,
    deadlineBreached: task.deadlineBreached ?? false, isOverdue: task.isOverdue ?? false, crewSize: task.crewSize ?? 0,
    mandatoryDueDate: task.mandatoryDueDate ?? null, scheduledStart: task.scheduledStart ?? null, scheduledEnd: task.scheduledEnd ?? null,
    activeExecutionId: executionId ?? task.activeExecutionId ?? null, dataOrigin: task.dataOrigin ?? null,
    assignees: [{ executorId: userId, name: "", qualifications: [] }], summary: task.summary ?? "",
  };
}

export function workspaceReportBundle(entry: WorkspaceReportEntry, userId: string, online?: TaskBundle): TaskBundle {
  const { draft, execution } = entry;
  const task = online?.task ?? workspaceReportTask(entry.task, userId, execution?.id);
  const base = online?.execution;
  const checks = base?.checklist ?? execution?.checklist.map(item => ({
    ...item, answerKind: item.answerKind === "boolean" || item.answerKind === "number" ? item.answerKind : "text" as const,
    answer: item.answer ?? null, unit: item.unit ?? null, required: !!item.required,
    photoRequired: !!item.photoRequired, visualVerifiability: item.visualVerifiability ?? "not_verifiable" as const,
  }));
  return {
    ...online, task, review: online?.review ?? null, decision: online?.decision ?? null,
    allowedActions: online?.allowedActions ?? entry.allowedActions,
    execution: execution && checks ? {
      ...base, id: execution.id, taskId: task.id, attemptNumber: execution.attemptNumber,
      state: execution.state === "submitted" ? "submitted" : "draft",
      narrative: draft?.narrative ?? base?.narrative ?? execution.narrative ?? "",
      checklist: checks.map(item => ({ ...item, answer: draft?.answers && item.id in draft.answers ? draft.answers[item.id] : item.answer })),
      actual: draft?.actual === null ? undefined : draft?.actual ?? base?.actual ?? execution.actual,
      readings: draft?.readings ?? base?.readings ?? execution.readings,
      acts: base?.acts ?? execution.acts,
      photos: base?.photos ?? execution.photos.map(p => ({
        ...p, phase: p.phase as "before" | "after", label: p.viewKey, capturedAt: null, uploadedAt: "",
        status: "uploaded" as const, url: `/api/v1/maintenance/photos/${encodeURIComponent(p.id)}/content`,
      })),
      submittedAt: base?.submittedAt ?? null,
    } : null,
  };
}

export function workspaceReportTarget(bundle: Pick<TaskBundle, "task" | "execution">, entry: WorkspaceReportEntry): WorkspaceReportTarget | null {
  return bundle.task.id === entry.task.id && bundle.task.revision === entry.task.revision && bundle.execution &&
    bundle.execution.id === entry.execution?.id ? { taskId: bundle.task.id, revision: bundle.task.revision, executionId: bundle.execution.id } : null;
}

let port: MessagePort | undefined;
let nextId = 0;
let listeners: Array<(value: MessagePort) => void> = [];
const pending = new Map<number, (response: { result?: unknown; error?: string }) => void>();

export function hasWorkspaceReports() {
  return typeof navigator !== "undefined" && navigator.userAgent.includes(" FixRateReports/1");
}

export function installWorkspaceReports() {
  if (!hasWorkspaceReports()) return;
  window.addEventListener("message", event => {
    if (window.top !== window || event.source !== null || event.data !== "fixrate-reports" || event.ports.length !== 1) return;
    port?.close();
    port = event.ports[0];
    port.onmessage = message => {
      try {
        const response = JSON.parse(message.data);
        pending.get(response.id)?.(response);
      } catch { /* Ignore malformed transport messages. */ }
    };
    listeners.splice(0).forEach(ready => ready(port!));
  });
}

export async function workspaceReportCall<T>(action: string, fields: Record<string, unknown> = {}): Promise<T> {
  if (!hasWorkspaceReports()) throw new Error("Локальные отчёты доступны только в приложении FixRate.");
  const channel = port ?? await new Promise<MessagePort>((resolve, reject) => {
    const done = (value: MessagePort) => { window.clearTimeout(timer); resolve(value); };
    const timer = window.setTimeout(() => {
      listeners = listeners.filter(callback => callback !== done);
      reject(new Error("Не удалось подключить локальное хранилище."));
    }, 2500);
    listeners.push(done);
  });
  return new Promise<T>((resolve, reject) => {
    const id = ++nextId;
    const timer = window.setTimeout(() => {
      pending.delete(id);
      reject(new Error("Локальная операция не подтверждена. Откройте отчёт заново."));
    }, 45_000);
    pending.set(id, response => {
      pending.delete(id);
      window.clearTimeout(timer);
      if (response.error) reject(new Error(response.error));
      else resolve(response.result as T);
    });
    channel.postMessage(JSON.stringify({ ...fields, action, id }));
  });
}

export const readWorkspaceProfile = () => workspaceReportCall<SessionProfile | null>("profile");

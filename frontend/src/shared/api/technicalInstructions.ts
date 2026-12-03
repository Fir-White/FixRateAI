import { request } from "./request";
import type { ChatModelPreference } from "./assistant";

export type InstructionType = "procedure" | "manual" | "regulation" | "passport" | "other";
export type InstructionStatus = "draft" | "approved" | "archived";
export type InstructionPart = { text: string; section: string | null; page: number | null };
export interface InstructionFormData {
  title: string | null;
  description: string;
  document_type: InstructionType;
  operation_ids: string[];
  equipment_id: string | null;
  manufacturer: string | null;
  model: string | null;
  edition_label: string | null;
  effective_from: string | null;
  source_ref: string | null;
}
export interface InstructionSummary extends InstructionFormData {
  title: string;
  document_id: string;
  revision: number;
  status: InstructionStatus;
  original_name: string | null;
  extraction_error: string | null;
}
export interface InstructionDetails extends InstructionSummary {
  parts: InstructionPart[];
  warnings: string[];
}
export type TaskInstruction = Pick<InstructionSummary, "document_id" | "revision" | "title" | "edition_label" | "effective_from" | "equipment_id">;
export interface TaskInstructionPreview {
  task_id: string;
  expected_revision: number;
  before: TaskInstruction[];
  after: TaskInstruction[];
  can_apply: boolean;
  preview_digest: string;
}
export type ProposalSide = "before" | "after";
export interface StartedInstructionPreview extends TaskInstructionPreview {
  execution_id: string;
}
export interface StartedInstructionProposal extends StartedInstructionPreview {
  proposal_id: string;
  reason: string;
  status: "pending" | "stale" | "confirmed";
  revision?: number;
}
type InstructionChangeCommand = { expected_revision: number; preview_digest: string; request_id: string; reason: string };
type TaskInstructionContent = Pick<InstructionDetails, "document_id" | "revision" | "title" | "parts" | "warnings">;
type Page = { items: InstructionSummary[]; has_more: boolean };

const MAINTENANCE = "/api/v1/maintenance";
const BASE = `${MAINTENANCE}/technical-instructions`;
const documentPath = (id: string) => `${BASE}/${encodeURIComponent(id)}`;
const versionPath = (id: string, revision: number) => `${documentPath(id)}/revisions/${revision}`;
const orderPath = (taskId: string) => `${MAINTENANCE}/tasks/${encodeURIComponent(taskId)}/instructions`;
const changePath = (taskId: string) => `${MAINTENANCE}/tasks/${encodeURIComponent(taskId)}/instruction-change`;
const proposalsPath = (taskId: string) => `${changePath(taskId)}/proposals`;
const post = <T>(url: string, data: unknown) => request<T>(url, { method: "POST", body: JSON.stringify(data) });

export const technicalInstructions = {
  list: (operationId: string, offset: number) => request<Page>(
    `${BASE}?${new URLSearchParams({ operation_id: operationId, offset: String(offset) })}`,
  ),
  history: (id: string, offset: number) => request<Page>(`${documentPath(id)}/revisions?offset=${offset}`),
  read: (id: string, version: number) => request<InstructionDetails>(versionPath(id, version)),
  original: (id: string, version: number) => `${versionPath(id, version)}/original`,
  xlsx: (id: string, version: number, operationId: string) =>
    `${versionPath(id, version)}/xlsx?${new URLSearchParams({ operation_id: operationId })}`,
  create: (data: InstructionFormData, content: string, requestId: string) =>
    post<InstructionDetails>(BASE, { ...data, content, request_id: requestId }),
  generationModel: () => request<ChatModelPreference & { selection_token: string }>(
    "/api/v1/assistant/model-preference?instruction_context=true",
  ),
  generate: (operationId: string, equipmentId: string, requestId: string, modelToken: string) =>
    post<InstructionDetails>(`${BASE}/generate`, {
      operation_id: operationId, equipment_id: equipmentId, request_id: requestId, expected_model: modelToken,
    }),
  revise: (id: string, version: number, data: InstructionFormData, content: string | null, requestId: string) =>
    post<InstructionDetails>(`${documentPath(id)}/revisions`, { ...data, content, expected_revision: version, request_id: requestId }),
  upload(data: InstructionFormData, file: File, requestId: string, current?: InstructionDetails) {
    const body = new FormData();
    body.set("file", file);
    body.set("metadata", JSON.stringify({
      ...data, request_id: requestId,
      ...(current && { document_id: current.document_id, expected_revision: current.revision }),
    }));
    return request<InstructionDetails>(`${BASE}/upload`, { method: "POST", body });
  },
  approve: (id: string, revision: number) =>
    post<InstructionDetails>(`${documentPath(id)}/approve`, { expected_revision: revision }),
  archive: (id: string, revision: number, expected: number) =>
    post<InstructionDetails>(`${versionPath(id, revision)}/archive`, { expected_revision: expected }),
  forTask: (taskId: string) => request<{ scope: "current" | "frozen"; items: TaskInstruction[]; warning: string | null }>(orderPath(taskId)),
  readForTask: (taskId: string, documentId: string) =>
    request<TaskInstructionContent>(`${orderPath(taskId)}/${encodeURIComponent(documentId)}`),
  previewTaskChange: (taskId: string) => request<TaskInstructionPreview>(changePath(taskId)),
  confirmTaskChange: (taskId: string, body: InstructionChangeCommand) =>
    post<{task_id: string; revision: number; items: TaskInstruction[]}>(`${changePath(taskId)}/confirm`, body),
  previewStartedChange: (taskId: string) => request<StartedInstructionPreview>(`${proposalsPath(taskId)}/preview`),
  proposeStartedChange: (taskId: string, body: InstructionChangeCommand & { execution_id: string }) =>
    post<StartedInstructionProposal>(proposalsPath(taskId), body),
  startedProposals: (taskId: string, proposalId: string | null) => request<{ items: StartedInstructionProposal[] }>(
    `${proposalsPath(taskId)}${proposalId ? `?${new URLSearchParams({proposal_id: proposalId})}` : ""}`,
  ),
  readProposalDocument: (taskId: string, proposalId: string, side: ProposalSide, documentId: string) =>
    request<TaskInstructionContent>(`${orderPath(taskId)}/${encodeURIComponent(documentId)}?${new URLSearchParams({proposal_id: proposalId, side})}`),
  confirmStartedProposal: (taskId: string, proposalId: string, body: { expected_revision: number; execution_id: string }) =>
    post<StartedInstructionProposal>(`${proposalsPath(taskId)}/${encodeURIComponent(proposalId)}/confirm`, body),
};

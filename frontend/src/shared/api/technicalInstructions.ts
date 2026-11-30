import { request } from "./request";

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
type TaskInstructionContent = Pick<InstructionDetails, "document_id" | "revision" | "title" | "parts" | "warnings">;
type Page = { items: InstructionSummary[]; has_more: boolean };

const MAINTENANCE = "/api/v1/maintenance";
const BASE = `${MAINTENANCE}/technical-instructions`;
const documentPath = (id: string) => `${BASE}/${encodeURIComponent(id)}`;
const versionPath = (id: string, revision: number) => `${documentPath(id)}/revisions/${revision}`;
const orderPath = (taskId: string) => `${MAINTENANCE}/tasks/${encodeURIComponent(taskId)}/instructions`;
const post = <T>(url: string, data: unknown) => request<T>(url, { method: "POST", body: JSON.stringify(data) });

export const technicalInstructions = {
  list: (operationId: string, offset: number) => request<Page>(
    `${BASE}?${new URLSearchParams({ operation_id: operationId, offset: String(offset) })}`,
  ),
  history: (id: string, offset: number) => request<Page>(`${documentPath(id)}/revisions?offset=${offset}`),
  read: (id: string, version: number) => request<InstructionDetails>(versionPath(id, version)),
  original: (id: string, version: number) => `${versionPath(id, version)}/original`,
  create: (data: InstructionFormData, content: string, requestId: string) =>
    post<InstructionDetails>(BASE, { ...data, content, request_id: requestId }),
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
};

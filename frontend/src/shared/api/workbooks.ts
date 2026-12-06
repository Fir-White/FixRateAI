import { request } from './request';
import type { CatalogPreview } from './catalogImports';
import type { InstructionDetails } from './technicalInstructions';
import type { ServiceConfiguration } from '@/shared/types/management';

const root = '/api/v1/maintenance/workbooks';
const book = (id: string) => `${root}/${encodeURIComponent(id)}`;
const versions = (id: string) => `${book(id)}/versions`;
const ver = (id: string, version: number) => `${versions(id)}/${version}`;
const post = (value: object): RequestInit => ({method:'POST',body:JSON.stringify(value)});

export interface WorkbookVersion {
  book_id: string;
  version: number;
  filename: string;
  sha256: string;
  size_bytes: number;
  created_at: string;
  document_type: WorkbookType;
}
export type WorkbookType = 'other' | 'registry' | 'maintenance_schedule' | 'parts';
interface WorkbookPage {items: WorkbookVersion[]; total: number}
export interface WorkbookCellStyle {
  color?: string; fill?: string; bold?: boolean; italic?: boolean; underline?: boolean; align?: 'left'|'center'|'right';
  borders?: Partial<Record<'top'|'bottom'|'left'|'right',{color?:string; line:string; width:number}>>;
}
export interface WorkbookMatch {number:number; key:string; offset:number}
export interface WorkbookSearchMatch extends WorkbookMatch {sheet:string}
export interface WorkbookSheetRow {
  number: number; values: Record<string, string>; locked: string[]; registry_revision: string | null; removable:boolean;
  styles?: Record<string, string>; formulas?: Record<string, string>;
}
export interface WorkbookSheet {
  sheets: string[]; sheet: string; latest_version: number; total: number; limit: number; registry: boolean; can_add: boolean;
  registry_kind: 'equipment' | 'maintenance' | 'part' | null;
  columns: {key: string; title: string; editable: boolean}[];
  rows: WorkbookSheetRow[];
  appearance?: {
    widths: [first:number,last:number,width:number][]; heights: Record<number,number>;
    merges: [left:number,top:number,right:number,bottom:number][]; styles: Record<string, WorkbookCellStyle>;
    can_rename: boolean; can_delete: boolean;
  };
  matches?: WorkbookMatch[];
  matches_truncated?: boolean;
}
export interface SaveWorkbookCells {
  sheet: string; request_id: string; new_sheet?:boolean; rename_sheet?:string; delete_sheet?:boolean;
  edits: {row: number; values: Record<string, string>; registry_revision: string | null}[];
  added: Record<string, string>[];
  removed?:Record<number,string|null>;
  reason?:string;
}
export interface WorkbookCellsSaved {workbook: WorkbookVersion; registry_saved: number; last_row: number}

type OrderChange = {
  action: 'update'|'reschedule'; task_id: string; title: string; equipment: string|null;
  before_start: string|null; before_end: string|null; before_hours: string|null; before_note: string;
  planned_start: string|null; planned_end: string|null; planned_person_hours: string|null; note: string;
  due_date: string; worker_names: string[];
} | {action: 'blocked'; issue: string};
export interface OrderPreview {
  items: OrderChange[];
  can_apply: boolean;
  requires_assigned_confirmation: boolean;
  preview_digest: string|null;
}
interface OrderInput {row_number: number; reason: string}
export interface WorkbookOrderRow {row_number: number; task_id: string|null; title: string|null; issue: string|null}
interface OrderRows {items: WorkbookOrderRow[]; total: number; has_sheet: boolean; issue: string|null}
interface IssuedOrders {
  items: {task_id: string; title: string|null; planned_start_at: string|null; asset_code: string|null}[];
  has_more: boolean;
}
export interface WorkbookInstructionPreview {
  document_id: string;
  operation_id: string;
  expected_revision: number;
  preview_digest: string;
  changes: Partial<Record<'title'|'content', {before: string; after: string}>>;
}
export interface WorkbookOperationPreview {
  equipment_id: string;
  operation_id: string;
  binding_id: string;
  preview_digest: string;
  effective_from: string;
  enabled: boolean;
  instructions: {before: string; after: string};
}
interface OperationInput { reason: string; effective_from: string }

export const workbooks = {
  list: (offset: number) => request<WorkbookPage>(`${root}?offset=${offset}`),
  details: (id: string, version: number) => request<WorkbookVersion>(ver(id,version)),
  versions: (id: string, offset: number, signal?:AbortSignal) => request<WorkbookPage>(`${versions(id)}?offset=${offset}`,{signal}),
  download: (id: string, version: number) => `${ver(id,version)}/xlsx`,
  upload: (file: File, kind?:WorkbookType) => {
    const body = new FormData(); body.append('file',file);
    if (kind) body.append('document_type',kind);
    return request<WorkbookVersion>(root,{method:'POST',body});
  },
  fromCatalog: (id: string, signal?:AbortSignal) =>
    request<WorkbookVersion>(`${root}/from-catalog/${encodeURIComponent(id)}`,{method:'POST',signal}),
  fromRegistry: () => request<WorkbookVersion>(`${root}/from-registry`,{method:'POST'}),
  setType: (id:string,current:WorkbookType,next:WorkbookType) =>
    request<WorkbookVersion>(`${book(id)}/type`,{method:'PATCH',body:JSON.stringify({expected_type:current,document_type:next})}),
  catalog: (id: string, version: number) => request<{import_id: string}>(`${ver(id,version)}/catalog`,{method:'POST'}),
  catalogPreview: (id:string, version:number) => request<CatalogPreview>(`${ver(id,version)}/catalog/preview`),
  search: (id:string, version:number, q:string) =>
    request<{matches:WorkbookSearchMatch[];truncated:boolean}>(`${ver(id,version)}/search?${new URLSearchParams({q})}`),
  cells: (id: string, version: number, sheet: string, offset: number, find = '') => {
    const query = new URLSearchParams({offset: String(offset)});
    if (sheet) query.set('sheet', sheet);
    if (find) query.set('find', find);
    return request<WorkbookSheet>(`${ver(id,version)}/cells?${query}`);
  },
  saveCells: (id: string, version: number, command: SaveWorkbookCells) =>
    request<WorkbookCellsSaved>(`${ver(id,version)}/cells`,post(command)),
  issuedOrders: (q: string, offset: number) => request<IssuedOrders>(`${root}/issued-orders?${new URLSearchParams({q,offset:String(offset)})}`),
  orderRows: (id: string, version: number, offset: number) => request<OrderRows>(`${ver(id,version)}/order-changes?offset=${offset}`),
  orderPreview: (id: string, version: number, body: OrderInput) =>
    request<OrderPreview>(`${ver(id,version)}/order-changes/preview`,post(body),{readOnly:true}),
  orderApply: (id: string, version: number, body: OrderInput & {preview_digest: string; idempotency_key: string; confirm_assigned: boolean}) =>
    request<{items:{task_id:string;revision:number}[]}>(`${ver(id,version)}/order-changes/apply`,post(body)),
  instructionPreview: (id: string, version: number, reason: string) =>
    request<WorkbookInstructionPreview>(`${ver(id,version)}/instruction-changes/preview`,post({reason}),{readOnly:true}),
  instructionApply: (id: string, version: number, body: { reason: string; preview_digest: string; request_id: string }) =>
    request<InstructionDetails>(`${ver(id,version)}/instruction-changes/apply`,post(body)),
  operationDownload: (equipmentId: string, bindingId: string) =>
    `/api/v1/maintenance/equipment/${encodeURIComponent(equipmentId)}/service-configurations/${encodeURIComponent(bindingId)}/xlsx`,
  operationPreview: (id: string, version: number, body: OperationInput) =>
    request<WorkbookOperationPreview>(`${ver(id,version)}/operation-changes/preview`,post(body),{readOnly:true}),
  operationApply: (id: string, version: number, body: OperationInput & {preview_digest: string; request_id: string}) =>
    request<ServiceConfiguration>(`${ver(id,version)}/operation-changes/apply`,post(body)),
};

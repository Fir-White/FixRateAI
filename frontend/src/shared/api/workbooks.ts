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
  author_name?: string | null;
  duplicate?: boolean;
}
export type WorkbookType = 'other' | 'registry' | 'maintenance_schedule' | 'parts' | 'procurement_plan';
export type SchedulePurpose = 'maintenance_schedule'|'procurement_plan'|'other';
export interface SheetChoice {included?:boolean; purpose?:SchedulePurpose; system_id?:string}
export interface ScheduleOptions {year?:number; sheets?:Record<string,SheetChoice>}
export interface ReviewSheet {
  sheet:string; hidden:boolean; included:boolean; explicit:boolean; purpose:WorkbookType; proposed:SchedulePurpose|null;
  axis:'days'|'months'|'operations'|null; system_id:string|null;
}
export type ScheduleState = 'unchecked'|'source_only'|'needs_data'|'requires_review'|'update_failed'|'ready'|'updated'|'current';
export interface ScheduleIssue {
  message:string;sheet:string;row:number|null;offset:number;column:string|null;task_id?:string|null;task_title?:string|null;code?:string;
}
export interface ScheduleSource {
  sheet:string; axis:'days'|'months'|'operations'; year?:number|null; rows:number; groups:number; operations:number; nested:number;
  frequencies:number; calendar_columns:number; marks:number; day_night:number; details:number; resource:number;
  formulas:number; formula_checks?:number; missing_duration:number;
  sections?:{axis:'days'|'months'|'operations';year:number|null;header_row:number;operations:number}[];
}
export interface ScheduleCheck {
  state:ScheduleState; recognized:number; added:number; changed:number; starts_on:string|null; ends_on:string|null;
  issue_count:number; issues:ScheduleIssue[]; pending?:number; sources?:ScheduleSource[];
  sheets?:ReviewSheet[]; options?:ScheduleOptions; systems?:{id:string;name:string}[];
  procurement?:{month:string;items:number;rubles:string}[];
}
export interface PreparationMark {
  column:string; period:number; value:string; kind:'regular'|'day'|'night'|'combined'|'unsupported';
  formula?:boolean; formula_text?:string|null;
}
export interface PreparationSourceRow {
  row:number; code:string; title:string; group:string; kind:string; frequency:string; source_hours:string;
  column?:string; offset?:number; candidates?:PreparationCandidate[];
  marks:PreparationMark[];
}
export type PreparationField = 'code'|'kind'|'frequency'|'site'|'system'|'system_code'|'equipment'|'equipment_code'|
  'equipment_group'|'room'|'duration'|'norm'|'norm_unit'|'crew'|'part'|'part_quantity'|'resource'|'actual_runtime';
export type PreparationCandidateField=PreparationField|'operation'|'group'|'usage_unclassified'|'plan_year'|'plan_month'|'period';
export interface PreparationCandidate {
  field:PreparationCandidateField; value:string; raw:string; sheet:string; row:number; column:string;
  range?:string|null; address?:string; formula_text?:string|null; raw_truncated?:boolean;
  rule:string; confirmation:'unconfirmed'; formula:boolean;
}
export interface PreparationManualMapping {
  header_row:number; title_column:string; first_data_row?:number|null; last_data_row?:number|null;
  axis:'days'|'months'|'operations'; calendar_start_column?:string|null; calendar_end_column?:string|null;
  period_row?:number|null; period_start?:number|null; month?:number|null; columns?:Partial<Record<PreparationField,string>>;
}
export interface PreparationSection {
  header_row:number; title:string; axis:'days'|'months'|'operations'; month:number|null; rows:PreparationSourceRow[];
  year?:number|null; subject?:'schedule'|'operations'|'equipment'|'parts'; manual?:boolean;
}
export interface PreparationSheet {name:string; sections:PreparationSection[]}
export interface PreparationSourceContext {
  book_id:string; version:number; source_sha256:string; sheet:string; header_row:number;
  row:PreparationSourceRow;
}
export interface PreparationChoice {
  asset_code:string; asset_name:string; operation_code:string; operation_name:string; system_name:string;
}
export type PreparationMarkOverride='regular'|'day'|'night'|'skip';
export interface PreparationBinding {row:number; asset_code:string; operation_code:string; planned_hours?:string|null;
  columns?:string[]|null; mark_overrides?:Record<string,PreparationMarkOverride>;}
export interface PreparationQuantityRule {
  header_row:number; scope:'month'|'year'; annual_column?:string|null;
  weekdays?:number[]; excluded_dates?:string[]; use_cached_formula?:boolean;
}
export interface PreparationSettings {
  sheet:string; year?:number|null; month?:number|null; day_start?:string|null; night_start?:string|null; default_start?:string|null;
  regular_times?:string[]; day_times?:string[]; night_times?:string[]; night_after_midnight_times?:string[];
  month_day?:number|null; combined_shift?:'day'|'night'|'both'|null; confirmed_marks:boolean; deadline_same_day:boolean;
  deadline_days?:number|null; manual?:PreparationManualMapping|null;
  quantity_rules?:PreparationQuantityRule[];
  bindings:PreparationBinding[];
}
interface PreparationData {
  sheets:PreparationSheet[]; source_sheets:string[]; choices:PreparationChoice[];
  source_sha256:string;
  settings:PreparationSettings|null; settings_by_sheet:Record<string,PreparationSettings>;
  suggestions:Record<string,PreparationSettings>; revision:number;
}
export interface PreparationPreview {
  rows:{key:string;sheet:string;row:number;column:string;asset_code:string;operation_code:string;
    start:string;end?:string;deadline:string;planned_hours:string|null;execution_slot?:number;source_day?:string;
    status:'create'|'update'|'blocked'|'existing';
    asset_name?:string;operation_name?:string;normative_hours?:string;normative_unit?:string}[];
  total:number; pending:number; added:number; changed:number; issues:ScheduleIssue[]; issue_count:number;
  unselected:number; confirmation_token:string|null;
  readiness?:{confirmed_labor:number;total_occurrences:number};
}
export interface PreparationCommand {
  settings:PreparationSettings; request_id:string; expected_revision:number; confirmation_token?:string|null;
}
interface PreparationResult {preview:PreparationPreview; applied:boolean; revision:number; settings?:PreparationSettings}
export type RowLinkTarget = {
  binding_id:string;binding_revision:number;equipment_id:string;operation_template_id:string;
  maintenance_rule_id:string;regulation_edition_id:string;
};
export type RowLinkChoice = RowLinkTarget & {
  asset_code:string;asset_name:string;operation_code:string;operation_name:string;
  system_name:string;rule_version:number;edition_code:string;effective_from:string;effective_until:string|null;
};
export type RowLinkInput = {
  row:number;header_row:number;address:string;target:RowLinkTarget;supersedes_revision?:number|null;
};
export type RowLinksPreviewInput = {
  sheet:string;checked_on:string;source_sha256:string;expected_revision:number;reason:string;
  manual?:PreparationManualMapping|null;rows:RowLinkInput[];
};
export type RowLinksCommand = RowLinksPreviewInput & {request_id:string};
export type RowLinkFacts = RowLinkInput & {
  rule:string;range:string|null;rule_version:number;edition_code:string;
  norm_source:{address:string|null;state:'unmapped'|'missing'|'blank'|'literal'|'formula'|'merged'|'ambiguous'|'error';
    range?:string;anchor?:string};
};
export type SavedRowLink = RowLinkFacts & {
  revision:number;book_id:string;version:number;sheet:string;source_sha256:string;
  checked_on:string;reason:string;author_id:string;confirmed_at:string;
};
export type RowLinksPreview = {
  revision:number;can_confirm:boolean;links:RowLinkFacts[];
  issues:{code:string;message:string;sheet:string;row:number;address:string}[];
};
export type RowLinksResult = {revision:number;confirmed_count:number;applied:false;links:SavedRowLink[]};
type RowLinksPage<T> = {revision:number;items:T[];next_offset:number|null};
const rowLinks = (id:string,version:number) => `${ver(id,version)}/preparation/row-links`;
export type WorkbookNormCandidate = {
  id:string;value:string;unit:'person_hour'|'elapsed_hour';scope:'per_asset';
  evidence:RowLinkTarget & {edition_code:string;rule_version:number;methodology_ref:string;rule_source_ref:string;
    asset_code:string;operation_name:string;checked_on:string};
};
export type WorkbookNormDecision = {
  revision:number;action:'accept'|'correct'|'reject';previous_candidate:WorkbookNormCandidate;
  reviewed_candidate:WorkbookNormCandidate|null;author_id:string;decided_at:string;reason:string;
};
export type WorkbookNormCommand = {
  request_id:string;expected_revision:number;action:WorkbookNormDecision['action'];candidate_id:string;
  reason:string;replacement_binding_id?:string;replacement_candidate_id?:string;
};
export type WorkbookNormReviewData = {
  candidate:WorkbookNormCandidate|null;decision_revision:number;last_decision:WorkbookNormDecision|null;
  status:'CANDIDATE'|'UNKNOWN'|'HISTORICAL'|'NOT_APPLICABLE';
  history?:WorkbookNormDecision[];next_offset?:number|null;affects_normative:false;
};
type LinkCoordinate = Pick<SavedRowLink,'sheet'|'row'|'revision'>;
const normReview=(id:string,version:number,link:LinkCoordinate,fields:Record<string,string>)=>
  `${rowLinks(id,version)}/${link.row}/norm-review?${new URLSearchParams({sheet:link.sheet,link_revision:String(link.revision),...fields})}`;
export interface ScheduleFile {
  book_id:string|null; catalog_id:string|null; filename:string; document_type:WorkbookType; version:number|null;
  created_at:string; starts_on:string|null; ends_on:string|null; state:ScheduleState;
  sheet_count?:number|null; systems?:string[];
}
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
  sheets: string[]; sheet: string; latest_version: number; total: number; limit: number; offset?: number; registry: boolean; can_add: boolean;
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
  inserts?: {before_row:number;values:Record<string,string>[]}[];
  removed?:Record<number,string|null>;
  reason?:string;
  sync_schedule?:boolean;
  document_type?:WorkbookType;
  expected_type?:WorkbookType;
  schedule_options?:ScheduleOptions;
  publish_schedule?:boolean;
}
export interface WorkbookCellsSaved {workbook: WorkbookVersion; registry_saved: number; last_row: number; schedule?:ScheduleCheck|null}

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

type DiffText = {text:string;truncated:boolean};
type DiffRevision = {version:number|null;sha256:string};
export type WorkbookDiffCell = {
  source_type:string;
  text:DiffText|null;
  raw:DiffText|null;
  formula:{text:DiffText;type:string;ref:string|null;si:string|null;attributes:Record<string,string>}|null;
  cache:{source_type:string;raw:DiffText;text:DiffText|null}|null;
  number_format:{kind:'builtin'|'custom';value:DiffText}|null;
};
type DiffSheetState = 'visible'|'hidden'|'veryHidden';
type DiffSheet = {position:number;state:DiffSheetState};
type DiffField = 'type'|'value'|'formula'|'cache'|'number_format';
export type WorkbookDiffItem =
  | {kind:'date_system';before:string;after:string}
  | {kind:'sheet';sheet:string;before:DiffSheet|null;after:DiffSheet|null}
  | {kind:'cell';sheet:string;row:number;column:string;change:'added'|'removed'|'modified';fields:DiffField[];
      sheet_state_before:DiffSheetState|null;sheet_state_after:DiffSheetState|null;
      before:WorkbookDiffCell|null;after:WorkbookDiffCell|null};
export type WorkbookDiff = {
  book_id:string;base:DiffRevision;target:DiffRevision;same_bytes:boolean;
  offset:number;limit:number;total:number;next_offset:number|null;items:WorkbookDiffItem[];
};
const diffPagination = (offset:number) => new URLSearchParams({offset:String(offset),limit:'25'});
function replacementForm(base:number,file:File) {
  const body=new FormData();
  body.append('file',file);
  body.append('expected_version',String(base));
  return body;
}

export const workbooks = {
  schedules: (offset:number,q:string,kind:WorkbookType|'')=>{
    const params=new URLSearchParams({offset:String(offset),q});
    if(kind)params.set('kind',kind);
    return request<{items:ScheduleFile[];total:number;site:string}>(`${root}/schedules?${params}`);
  },
  scheduleTemplate: root+'/schedule-template',
  scheduleCheck: (id:string,version:number,kind:WorkbookType)=>
    request<ScheduleCheck>(`${ver(id,version)}/schedule-check?${new URLSearchParams({document_type:kind})}`),
  preparation: (id:string,version:number,q?:string)=>request<PreparationData>(`${ver(id,version)}/preparation${q?'?'+new URLSearchParams({q}):''}`),
  preparationSource: (id:string,version:number,sheet:string,manual:PreparationManualMapping)=>
    request<{sheets:PreparationSheet[]}>(`${ver(id,version)}/preparation/source`,post({sheet,manual}),{readOnly:true}),
  preparationPreview: (id:string,version:number,settings:PreparationSettings)=>
    request<PreparationPreview>(`${ver(id,version)}/preparation/preview`,post(settings),{readOnly:true}),
  preparationCommit: (id:string,version:number,command:PreparationCommand)=>
    request<PreparationResult>(`${ver(id,version)}/preparation`,post(command)),
  rowLinkChoices: (id:string,version:number,checked_on:string,q:string,offset:number,signal?:AbortSignal)=>
    request<RowLinksPage<RowLinkChoice>>(`${rowLinks(id,version)}?${new URLSearchParams({checked_on,q,offset:String(offset)})}`,{signal}),
  rowLinkHistory: (id:string,version:number,sheet:string,history:boolean,offset:number,signal?:AbortSignal)=>
    request<RowLinksPage<SavedRowLink>>(`${rowLinks(id,version)}?${new URLSearchParams({sheet,history:String(history),offset:String(offset),limit:'50'})}`,{signal}),
  rowLinkCurrent: (id:string,version:number,sheet:string,rows:number[],signal?:AbortSignal)=>{
    const query=new URLSearchParams({sheet});rows.forEach(row=>query.append('rows',String(row)));
    return request<RowLinksPage<SavedRowLink>>(`${rowLinks(id,version)}?${query}`,{signal});
  },
  rowLinkPreview: (id:string,version:number,command:RowLinksPreviewInput,signal?:AbortSignal)=>
    request<RowLinksPreview>(`${rowLinks(id,version)}/preview`,{...post(command),signal},{readOnly:true}),
  rowLinkSave: (id:string,version:number,command:RowLinksCommand)=>
    request<RowLinksResult>(rowLinks(id,version),post(command)),
  normReview:(id:string,version:number,link:LinkCoordinate,fields:Record<string,string>={},signal?:AbortSignal)=>
    request<WorkbookNormReviewData>(normReview(id,version,link,fields),{signal}),
  normDecide:(id:string,version:number,link:LinkCoordinate,command:WorkbookNormCommand)=>
    request<WorkbookNormDecision>(normReview(id,version,link,{}),post(command)),
  list: (offset: number) => request<WorkbookPage>(`${root}?offset=${offset}`),
  details: (id: string, version: number, includeAnalysis = false) =>
    request<WorkbookVersion>(`${ver(id,version)}${includeAnalysis ? '?include_analysis=true' : ''}`),
  versions: (id: string, offset: number, signal?:AbortSignal) => request<WorkbookPage>(`${versions(id)}?offset=${offset}`,{signal}),
  diff: (id:string,version:number,base:number,offset:number,signal?:AbortSignal) => {
    const query=diffPagination(offset);
    query.set('base_version',String(base));
    return request<WorkbookDiff>(`${ver(id,version)}/diff?${query}`,{signal});
  },
  previewReplacement: (id:string,base:number,file:File,offset:number,signal?:AbortSignal) =>
    request<WorkbookDiff>(`${versions(id)}/from-file/preview?${diffPagination(offset)}`,
      {method:'POST',body:replacementForm(base,file),signal},{readOnly:true}),
  saveReplacement: (id:string,base:number,file:File,key:string) => {
    const body=replacementForm(base,file);
    body.append('idempotency_key',key);
    return request<WorkbookVersion>(`${versions(id)}/from-file`,{method:'POST',body});
  },
  download: (id: string, version: number, includeAnalysis = false) =>
    `${ver(id,version)}/xlsx${includeAnalysis ? '?include_analysis=true' : ''}`,
  remove: (id:string, version:number) => request<void>(`${book(id)}?${new URLSearchParams({expected_version:String(version)})}`,{method:'DELETE'}),
  upload: async (file: File, kind?:WorkbookType) => {
    const body = new FormData(); body.append('file',file);
    if (kind) body.append('document_type',kind);
    let duplicate=false;
    const saved=await request<WorkbookVersion>(root,{method:'POST',body},{onResponse:response=>{
      duplicate=response.headers.get('X-FixRate-Workbook-Duplicate')==='1';
    }});
    return {...saved,duplicate};
  },
  fromCatalog: (id: string, signal?:AbortSignal) =>
    request<WorkbookVersion>(`${root}/from-catalog/${encodeURIComponent(id)}`,{method:'POST',signal}),
  fromRegistry: () => request<WorkbookVersion>(`${root}/from-registry`,{method:'POST'}),
  setType: (id:string,current:WorkbookType,next:WorkbookType) =>
    request<WorkbookVersion>(`${book(id)}/type`,{method:'PATCH',body:JSON.stringify({expected_type:current,document_type:next})}),
  catalog: (id: string, version: number) => request<{import_id: string}>(`${ver(id,version)}/catalog`,{method:'POST'}),
  catalogPreview: (id:string, version:number) => request<CatalogPreview>(`${ver(id,version)}/catalog/preview`),
  search: (id:string, version:number, q:string, includeAnalysis = false) => {
    const query = new URLSearchParams({q});
    if (includeAnalysis) query.set('include_analysis', 'true');
    return request<{matches:WorkbookSearchMatch[];truncated:boolean}>(`${ver(id,version)}/search?${query}`);
  },
  cells: (id: string, version: number, sheet: string, offset: number, find = '', includeAnalysis = false, row?: number) => {
    const query = new URLSearchParams({offset: String(offset)});
    if (sheet) query.set('sheet', sheet);
    if (find) query.set('find', find);
    if (includeAnalysis) query.set('include_analysis', 'true');
    if (row) query.set('row', String(row));
    return request<WorkbookSheet>(`${ver(id,version)}/cells?${query}`);
  },
  saveCells: (id: string, version: number, command: SaveWorkbookCells, includeAnalysis = false) =>
    request<WorkbookCellsSaved>(`${ver(id,version)}/cells${includeAnalysis ? '?include_analysis=true' : ''}`,post(command)),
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

export const procurementPlansQuery = (offset: number) => ({
  key: `procurement:${offset}`,
  load: () => workbooks.schedules(offset, '', 'procurement_plan'),
});

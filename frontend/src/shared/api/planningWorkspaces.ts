import {request} from './request';
import type {RequirementsRequest,RequirementsPreview} from './requirements';

export type WorkspacePeriod = {kind:'month';year:number;month:number}|{kind:'year';year:number;month?:null};
export interface WorkspaceSource {
  source_kind:'workbook';book_id:string;version:number;source_sha256:string;sheet:string|null;rows:number[]|null;
}
export interface PlanningPreparation {
  workspace_id:string;site_id:string;title:string;intent:'calculate'|'transfer';period:WorkspacePeriod|null;
  date_from:string|null;date_to_exclusive:string|null;timezone:string;system_ids:string[];
  revision:number;created_at:string;updated_at:string;created_by:string;
  source_refs:WorkspaceSource[];source_count:number;
  source_states:{book_id:string;version:number;filename:string|null;available:boolean;newer_version_available:boolean}[];
  selected_plan:{draft_id:string;revision:number;title:string;starts_on:string;ends_on:string;total_person_hours:string;validation_status:string;stale:boolean;published_count:number}|null;
  total_person_hours:string|null;published_count:number;
  readiness:Record<string,{status:'ready'|'partial'|'blocked'|'not_evaluated';allowed:boolean;stale:boolean}>;
  issues:{code:string;message:string;blocks:string[]}[];
}
export interface CreatePreparation {
  request_id:string;expected_revision:0;title:string;intent:'calculate'|'transfer';period:WorkspacePeriod|null;
  system_ids:string[];source_refs:WorkspaceSource[];
}
export interface UpdatePreparation {
  request_id:string;expected_revision:number;title?:string;period?:WorkspacePeriod|null;
  system_ids?:string[];source_refs?:WorkspaceSource[];
}
export interface WorkspaceCompositionPreview {
  workspace_id:string;workspace_revision:number;scope_sha256:string;selected_rows_count:number;unique_binding_count:number;
  requirements_input:RequirementsRequest;requirements_preview:RequirementsPreview;can_continue:boolean;
}
export interface SelectWorkspacePlan {request_id:string;expected_revision:number;draft_id:string;plan_revision:number}
const base='/api/v1/maintenance/planning-workspaces';
export const planningWorkspacesApi={
  list:(offset=0)=>request<{items:PlanningPreparation[];total:number;offset:number;limit:number}>(`${base}?offset=${offset}`),
  read:(id:string)=>request<PlanningPreparation>(`${base}/${encodeURIComponent(id)}`),
  create:(body:CreatePreparation,siteId:string)=>request<PlanningPreparation>(base,{
    method:'POST',headers:{'X-Expected-Site-Id':siteId},body:JSON.stringify(body)}),
  update:(id:string,body:UpdatePreparation)=>request<PlanningPreparation>(`${base}/${encodeURIComponent(id)}`,{method:'PATCH',body:JSON.stringify(body)}),
  selectPlan:(id:string,body:SelectWorkspacePlan)=>request<PlanningPreparation>(`${base}/${encodeURIComponent(id)}/selected-plan`,{method:'POST',body:JSON.stringify(body)}),
  composition:(id:string,body:{expected_revision:number;offset?:number;issue_offset?:number;expected_scope_sha256?:string})=>
    request<WorkspaceCompositionPreview>(`${base}/${encodeURIComponent(id)}/composition-preview`,{method:'POST',body:JSON.stringify(body)},{readOnly:true}),
};

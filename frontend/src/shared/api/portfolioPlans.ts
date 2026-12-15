import { request } from './request';
import type { DraftPolicy,DraftRecord,GenerationPreview } from './draftPlans';
import type { RequirementsRequest } from './requirements';

export type WorkbookEvidenceClaim={book_id:string;version:number;source_sha256:string;sheet:string;address:string;
  link_revision:number;requirement_id:string;reason:string};
export type WorkbookEvidenceFact=WorkbookEvidenceClaim & {book_name:string;anchor_address:string;confirmed_by:string;
  raw:string;cell_type:string;observed_on:string|null;period_address:string;deadline_on:null;placement:null;
  normative_title:string;normative_source_date:string;normative_due_date:string;normative_execution_slot?:number};
export interface WorkspaceScope {workspace_id:string;expected_revision:number;scope_sha256:string}
export interface PortfolioInput {kind:'portfolio';requirements:RequirementsRequest;policy:DraftPolicy;workbook_evidence?:WorkbookEvidenceClaim[];workspace_scope?:WorkspaceScope}
export interface PortfolioPreview extends GenerationPreview {excluded_occurrences:number;requirements_sha256:string;workbook_evidence?:WorkbookEvidenceFact[]}
export type DraftRevisionRef = Pick<DraftRecord,'draft_id'|'revision'>;
export type MonthlyVersion = Pick<DraftRecord,'draft_id'|'revision'|'title'|'starts_on'|'ends_on'|'import_id'>;
type MonthlySegmentRef = DraftRevisionRef & {occurrence_id:string;segment_id:string};
export interface MonthlyCheckIssue {
  code:string; occurrence_id?:string; drafts?:DraftRevisionRef[]; resource_id?:string;
  previous_segment?:MonthlySegmentRef; segment?:MonthlySegmentRef; overlap?:{start_at:string;end_at:string};
}
export interface MonthlyCheckReport {
  annual:DraftRevisionRef; months:DraftRevisionRef[]; consistent:boolean; release_readiness:'not_checked';
  expected_occurrences:number; accounted_once:number; total_issues:number; issue_counts:Record<string,number>; issues:MonthlyCheckIssue[];
  source_observations?:{year:number;months:string[];undated_facts:number;outside_year_facts:number;invalid_versions:number};
}
export const draftRevisionKey=(ref:DraftRevisionRef)=>`${ref.draft_id}:${ref.revision}`;
const base='/api/v1/maintenance/portfolio-plans';
export const portfolioPlansApi={
  list:(offset=0)=>request<{items:DraftRecord[];total:number}>(`${base}?offset=${offset}`),
  preview:(input:PortfolioInput)=>request<PortfolioPreview>(`${base}/preview`,{method:'POST',body:JSON.stringify(input)},{readOnly:true}),
  create:(input:PortfolioInput,preview_sha256:string,idempotency_key:string,title:string,reason:string)=>request<DraftRecord>(base,{method:'POST',body:JSON.stringify({input,preview_sha256,idempotency_key,title,reason})}),
  workbookEvidence:(id:string,revision:number)=>request<{items:WorkbookEvidenceFact[]}>(
    `${base}/${encodeURIComponent(id)}/workbook-evidence?${new URLSearchParams({revision:String(revision)})}`),
  monthlyVersions:(year:number,offset:number)=>request<{items:MonthlyVersion[];total:number}>(
    `/api/v1/assistant/workspace/drafts?${new URLSearchParams({monthly_year:String(year),offset:String(offset)})}`),
  monthlyCheck:(annual:DraftRevisionRef,months:DraftRevisionRef[])=>{
    const params=new URLSearchParams({annual_revision:String(annual.revision)});
    for (const month of months) params.append('months',draftRevisionKey(month));
    return request<MonthlyCheckReport>(`${base}/${encodeURIComponent(annual.draft_id)}/monthly-check?${params}`);
  },
  assemble:(annual:DraftRevisionRef,months:DraftRevisionRef[],title:string,reason:string,idempotency_key:string)=>
    request<DraftRecord>(`${base}/${encodeURIComponent(annual.draft_id)}/monthly-assembly`,{method:'POST',
      body:JSON.stringify({annual_revision:annual.revision,months,title,reason,idempotency_key})}),
};

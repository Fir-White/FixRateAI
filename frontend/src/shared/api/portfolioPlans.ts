import { request } from './request';
import type { DraftPolicy,DraftRecord,GenerationPreview } from './draftPlans';
import type { RequirementsRequest } from './requirements';

export type WorkbookEvidenceClaim={book_id:string;version:number;source_sha256:string;sheet:string;address:string;
  link_revision:number;requirement_id:string;reason:string};
export type WorkbookEvidenceFact=WorkbookEvidenceClaim & {book_name:string;anchor_address:string;confirmed_by:string;
  raw:string;cell_type:string;observed_on:string|null;period_address:string;deadline_on:null;placement:null;
  normative_title:string;normative_source_date:string;normative_due_date:string;normative_execution_slot?:number};
export interface PortfolioInput {kind:'portfolio';requirements:RequirementsRequest;policy:DraftPolicy;workbook_evidence?:WorkbookEvidenceClaim[]}
export interface PortfolioPreview extends GenerationPreview {excluded_occurrences:number;requirements_sha256:string;workbook_evidence?:WorkbookEvidenceFact[]}
const base='/api/v1/maintenance/portfolio-plans';
export const portfolioPlansApi={
  list:(offset=0)=>request<{items:DraftRecord[];total:number}>(`${base}?offset=${offset}`),
  preview:(input:PortfolioInput)=>request<PortfolioPreview>(`${base}/preview`,{method:'POST',body:JSON.stringify(input)},{readOnly:true}),
  create:(input:PortfolioInput,preview_sha256:string,idempotency_key:string,title:string,reason:string)=>request<DraftRecord>(base,{method:'POST',body:JSON.stringify({input,preview_sha256,idempotency_key,title,reason})}),
  workbookEvidence:(id:string,revision:number)=>request<{items:WorkbookEvidenceFact[]}>(
    `${base}/${encodeURIComponent(id)}/workbook-evidence?${new URLSearchParams({revision:String(revision)})}`),
};

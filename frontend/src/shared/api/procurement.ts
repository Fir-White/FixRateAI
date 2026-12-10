import {ApiError,request} from './request';
import type {MonthlyVersion} from './portfolioPlans';
import type {EquipmentRecord} from '../types/management';

export type DemandSource={kind:'occurrence';occurrence_id:string;equipment_id:string}
  |{kind:'component';component_id:string;occurrence_id?:string|null};
export interface DemandFacts {
  source:DemandSource;item_code:string;modification:string;unit:string;name:string;quantity:string;
  quantity_basis:string;needed_on:string|null;unit_price:string|null;price_basis:string|null;price_on:string|null;
  lead_time_months:number|null;purchase_day:{day:number;month_end_rule:'clip'|'same_day'}|null;active:boolean;
}
export interface DemandLine extends DemandFacts {
  source_key:string;line_version_id:string;line_revision:number;sheet_revision:number;equipment_id:string;
  recorded_by:string;recorded_at:string;purchase_on:string|null;currency:'RUB';
  source_snapshot:{equipment:{asset_code:string;name:string};occurrence?:{title:string;source_date:string;norm_ref:string};
    component?:{name:string;revision:number;current_usage:string;usage_unit:string;resource_basis:string|null;
      normative_replacement:{due_on:string|null;reason:string|null}}};
}
export interface DemandTotals {line_count:number;missing_price_count:number;undated_count:number;known_subtotal:string;total_amount:string|null;currency:'RUB'}
export interface DemandSheet {sheet_id:string;site_id:string;draft_id:string;plan_revision:number;revision:number}
export interface DemandPage {view:'lines';sheet:DemandSheet;plan_title:string;starts_on:string;ends_on:string;items:DemandLine[];
  total:number;offset:number;limit:number;totals:DemandTotals;horizon_totals:DemandTotals}
export interface DemandGroup {month:string|null;item_code:string;modification:string;unit:string;names:string[];quantity:string;
  line_count:number;known_subtotal:string;total_amount:string|null;missing_price_count:number;currency:'RUB'}
export type DemandGroupPage=Omit<DemandPage,'view'|'items'> & {view:'groups';items:DemandGroup[]};
export interface DemandReceipt {sheet_id:string;draft_id:string;plan_revision:number;sheet_revision:number;line:DemandLine}
export type DemandCommand=DemandFacts & {expected_sheet_revision:number;idempotency_key:string};
const path=(draft:string,revision:number)=>`/api/v1/maintenance/procurement/${encodeURIComponent(draft)}/versions/${revision}`;
export const procurementApi={
  plans:(offset:number)=>request<{items:MonthlyVersion[];total:number}>(
    `/api/v1/assistant/workspace/drafts?offset=${offset}`),
  equipment:(q:string,offset:number)=>request<{items:EquipmentRecord[];total:number}>(
    `/api/v1/assistant/workspace/equipment?${new URLSearchParams({q,offset:String(offset)})}`),
  read:(draft:string,revision:number,month:string,offset:number)=>request<DemandPage>(
    `${path(draft,revision)}?${new URLSearchParams({...month?{month}:{},offset:String(offset)})}`),
  groups:(draft:string,revision:number,month:string,offset:number)=>request<DemandGroupPage>(
    `${path(draft,revision)}?${new URLSearchParams({view:'groups',...month?{month}:{},offset:String(offset)})}`),
  save:(draft:string,revision:number,body:DemandCommand)=>request<DemandReceipt>(path(draft,revision)+'/lines',
    {method:'PUT',body:JSON.stringify(body)}),
  history:(draft:string,revision:number,key:string,offset=0)=>request<{sheet:DemandSheet;items:DemandLine[];total:number}>(
    `${path(draft,revision)}/history?${new URLSearchParams({source_key:key,offset:String(offset)})}`),
  // A missing sheet is distinct from a failed read. Only this specific 404 is an
  // editable empty state after the exact plan has independently been authorized.
  optional:async(draft:string,revision:number,month:string,offset:number,groups=false)=>{
    try{return await (groups?procurementApi.groups(draft,revision,month,offset):procurementApi.read(draft,revision,month,offset));}
    catch(error){if(error instanceof ApiError&&error.status===404)return null;throw error;}
  },
};

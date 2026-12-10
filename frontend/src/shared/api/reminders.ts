import {request} from './request';

export interface ReminderCommand {
  expected_revision:number;idempotency_key:string;enabled:boolean;recipient_user_id:string|null;
  sheet_id?:string|null;lead_time_months?:number|null;reminder_day?:{day:number;month_end_rule:'clip'|'same_day'}|null;
}
export interface ReminderData {
  settings:{revision:number;enabled:boolean;recipient_user_id:string|null;sheet_id?:string|null;component_id?:string;
    lead_time_months?:number|null;reminder_day?:{day:number;month_end_rule:'clip'|'same_day'}|null};
  recipients:{user_id:string;full_name:string}[];
  context:{title?:string;plan_revision?:number;draft_id?:string;name?:string}|null;
  estimate?:{target_on:string|null;reminder_on:string|null;reason:string|null};
}
const path=(componentId?:string)=>componentId?`/api/v1/maintenance/registry/components/${componentId}/reminder-settings`
  :'/api/v1/maintenance/procurement/reminder-settings';
export const remindersApi={
  read:(componentId?:string)=>request<ReminderData>(path(componentId)),
  save:(componentId:string|undefined,body:ReminderCommand)=>request<ReminderData>(path(componentId),{method:'PUT',body:JSON.stringify(body)}),
};

import type {DraftPolicy,ShiftBudgetSummary} from '@/shared/api/draftPlans';

export const shiftPolicy:DraftPolicy={
  format_version:2,capacity_hours_per_24h:null,capacity_confirmed:true,capacity_status:'confirmed',
  capacity_ref:'TEST ONLY explicit shift fund',day_start_minute:null,night_start_minute:null,
  access_status:'confirmed',access_mode:'unrestricted',access_ref:'TEST ONLY access',service_windows:[],
  shift_budget:{format_version:1,accounted_minutes:1320,planned_minutes:880,booking_charge_rule:'all_known_intervals'},
};
export const shiftSummary:ShiftBudgetSummary={
  format_version:1,scope:'whole_intersecting_shifts',capacity_confirmed:true,
  accounted_minutes_per_shift:1320,planned_minutes_per_shift:880,reserve_minutes_per_shift:440,
  shift_count:1,unknown_workers:0,available_budget_seconds:'52800',assigned_seconds:'50400',
  remaining_budget_seconds:'2400',excess_seconds:'0',
};

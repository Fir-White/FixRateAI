import type {DraftPolicy} from '@/shared/api/draftPlans';

export type CapacityMode='unknown'|'daily'|'shift';
export interface PolicyFormState {
  policy:DraftPolicy;
  mode:CapacityMode;
  dailyHours:string;
  accountedMinutes:string;
  plannedMinutes:string;
  chargeAllKnownIntervals:boolean;
}
type CapacityChanges=Partial<Pick<PolicyFormState,
  'mode'|'dailyHours'|'accountedMinutes'|'plannedMinutes'|'chargeAllKnownIntervals'>> & {capacityRef?:string};

const copyPolicy=(policy:DraftPolicy):DraftPolicy=>({
  ...policy,
  ...(policy.service_windows?{service_windows:policy.service_windows.map(window=>({...window}))}:{}),
  ...(policy.shift_budget?{shift_budget:{...policy.shift_budget}}:{}),
});

export function policyForm(policy:DraftPolicy):PolicyFormState {
  const shift=policy.shift_budget;
  return {
    policy:copyPolicy(policy),mode:shift?'shift':policy.capacity_hours_per_24h?'daily':'unknown',
    dailyHours:policy.capacity_hours_per_24h??'',
    accountedMinutes:shift?String(shift.accounted_minutes):'',
    plannedMinutes:shift?String(shift.planned_minutes):'',
    chargeAllKnownIntervals:shift?.booking_charge_rule==='all_known_intervals',
  };
}

export function changeCapacityForm(form:PolicyFormState,fields:CapacityChanges):PolicyFormState {
  const {capacityRef,...raw}=fields;
  const next={...form,...raw};
  return {...next,policy:{...form.policy,
    ...(capacityRef===undefined?{}:{capacity_ref:capacityRef}),
    capacity_confirmed:false,capacity_status:next.mode==='unknown'?'unknown':'provisional'}};
}

function positiveMinutes(raw:string):number|null {
  if(!/^\d+$/.test(raw))return null;
  const value=BigInt(raw);
  return value>0n&&value<=BigInt(Number.MAX_SAFE_INTEGER)?Number(value):null;
}

export function shiftReserveMinutes(form:PolicyFormState):number|null {
  if(form.mode!=='shift')return null;
  const accounted=positiveMinutes(form.accountedMinutes),planned=positiveMinutes(form.plannedMinutes);
  return accounted!==null&&planned!==null&&planned<=accounted?accounted-planned:null;
}

// Preserve the existing Decimal contract, including scientific notation, without
// rounding an invalid fraction into a permitted thousandth of an hour.
function validDailyHours(raw:string):boolean {
  const decimal=/^\+?(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:e([+-]?\d+))?$/i.exec(raw.replace(/_/g,'').trim());
  if(!decimal)return false;
  const fraction=decimal[2]??decimal[3]??'',digits=((decimal[1]??'0')+fraction).replace(/^0+/,'');
  if(!digits)return false;
  const exponent=Number(decimal[4]??'0'),scale=3+exponent-fraction.length;
  if(!Number.isSafeInteger(exponent)||!Number.isSafeInteger(scale))return false;
  let thousandths:bigint;
  if(scale>=0){
    if(scale>4)return false;
    thousandths=BigInt(digits)*10n**BigInt(scale);
  }else{
    if(-scale>digits.length)return false;
    const divisor=10n**BigInt(-scale),mantissa=BigInt(digits);
    if(mantissa%divisor)return false;
    thousandths=mantissa/divisor;
  }
  return thousandths>0n&&thousandths<=24000n;
}

export function serializePolicyForm(form:PolicyFormState):{policy:DraftPolicy|null;errors:Record<string,string>} {
  const policy=copyPolicy(form.policy),errors:Record<string,string>={};
  policy.format_version=2;
  if(form.mode!=='shift'&&'shift_budget' in policy)policy.shift_budget=null;
  if(form.mode==='unknown'){
    policy.capacity_hours_per_24h=null;
    policy.capacity_confirmed=false;policy.capacity_status='unknown';
    return {policy,errors};
  }
  if(form.mode==='daily'){
    if(!validDailyHours(form.dailyHours))errors.dailyHours='Укажите ёмкость больше 0 и не больше 24 часов, с точностью до 0,001 часа.';
    policy.capacity_hours_per_24h=form.dailyHours;
  }else{
    const accounted=positiveMinutes(form.accountedMinutes),planned=positiveMinutes(form.plannedMinutes);
    if(accounted===null)errors.accountedMinutes='Укажите положительное целое число минут в безопасном числовом диапазоне.';
    if(planned===null)errors.plannedMinutes='Укажите положительное целое число минут в безопасном числовом диапазоне.';
    if(accounted!==null&&planned!==null&&planned>accounted){
      errors.accountedMinutes='Учётный фонд не может быть меньше планового.';
      errors.plannedMinutes='Плановый фонд не может превышать учётный.';
    }
    if(!form.chargeAllKnownIntervals)errors.bookingChargeRule='Явно подтвердите учёт всех известных интервалов занятости.';
    policy.capacity_hours_per_24h=null;
    if(accounted!==null&&planned!==null)policy.shift_budget={
      format_version:1,accounted_minutes:accounted,planned_minutes:planned,booking_charge_rule:'all_known_intervals',
    };
  }
  const status=policy.capacity_status??(policy.capacity_confirmed?'confirmed':'provisional');
  policy.capacity_status=status;
  if(policy.capacity_confirmed!==(status==='confirmed'))errors.capacityStatus='Статус ёмкости не соответствует подтверждению.';
  if(status==='confirmed'&&!policy.capacity_ref.trim())errors.capacityRef='Укажите источник подтверждённой ёмкости.';
  return {policy:Object.keys(errors).length?null:policy,errors};
}

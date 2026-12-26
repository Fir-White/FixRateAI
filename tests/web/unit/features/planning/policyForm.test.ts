import {describe,expect,it} from 'vitest';
import {policyForm,changeCapacityForm,serializePolicyForm,shiftReserveMinutes} from '@/features/planning/policyForm';
import {newPolicy} from '@/features/planning/PolicyFields';
import {shiftPolicy} from './shiftBudgetFixture';

const configured=()=>changeCapacityForm(policyForm(newPolicy()),{
  mode:'shift',accountedMinutes:'600',plannedMinutes:'450',
  chargeAllKnownIntervals:true,capacityRef:'TEST ONLY explicitly configured capacity',
});

it('starts unknown without hidden shift values or a chosen booking rule',()=>{
  const form=policyForm(newPolicy());
  expect(form).toMatchObject({mode:'unknown',dailyHours:'',accountedMinutes:'',plannedMinutes:'',chargeAllKnownIntervals:false});
  const result=serializePolicyForm(form);
  expect(result.errors).toEqual({});
  expect(result.policy).not.toHaveProperty('shift_budget');
  expect(result.policy).toMatchObject({capacity_hours_per_24h:null,capacity_confirmed:false,capacity_status:'unknown'});
});

it('preserves legacy absent/null and saved shift policy without mutating the DTO',()=>{
  const absent=newPolicy(),explicit={...newPolicy(),shift_budget:null};
  expect(serializePolicyForm(policyForm(absent)).policy).not.toHaveProperty('shift_budget');
  expect(serializePolicyForm(policyForm(explicit)).policy).toHaveProperty('shift_budget',null);
  const original=structuredClone(shiftPolicy),form=policyForm(shiftPolicy);
  expect(form).toMatchObject({mode:'shift',accountedMinutes:'1320',plannedMinutes:'880',chargeAllKnownIntervals:true});
  expect(serializePolicyForm(form).policy).toEqual(shiftPolicy);
  expect(shiftPolicy).toEqual(original);
});

it('serializes explicit integer minutes, not hours, with a 150-minute reserve',()=>{
  const result=serializePolicyForm(configured());
  expect(result.errors).toEqual({});
  expect(result.policy).toMatchObject({
    format_version:2,capacity_hours_per_24h:null,capacity_confirmed:false,capacity_status:'provisional',
    shift_budget:{format_version:1,accounted_minutes:600,planned_minutes:450,booking_charge_rule:'all_known_intervals'},
  });
  const shift=result.policy!.shift_budget!;
  expect(shift.accounted_minutes-shift.planned_minutes).toBe(150);
});

describe.each(['accountedMinutes','plannedMinutes'] as const)('%s',field=>{
  it.each(['','0','-1','1.5','6e2','NaN','Infinity','9007199254740992'])('rejects %j without a fallback payload',value=>{
    const form=changeCapacityForm(configured(),{[field]:value});
    const result=serializePolicyForm(form);
    expect(result.policy).toBeNull();
    expect(result.errors[field]).toBeTruthy();
    expect(form[field]).toBe(value);
  });
});

it('requires an explicit booking rule even for an unconfirmed shift policy',()=>{
  const result=serializePolicyForm(changeCapacityForm(configured(),{chargeAllKnownIntervals:false}));
  expect(result.policy).toBeNull();expect(result.errors.bookingChargeRule).toBeTruthy();
});

it('allows a zero reserve and large valid minute counts without imposing 1440',()=>{
  const equal=serializePolicyForm(changeCapacityForm(configured(),{plannedMinutes:'600'}));
  expect(equal.errors).toEqual({});
  expect(equal.policy!.shift_budget).toMatchObject({accounted_minutes:600,planned_minutes:600});
  const large=serializePolicyForm(changeCapacityForm(configured(),{accountedMinutes:'2000',plannedMinutes:'1800'}));
  expect(large.errors).toEqual({});
  expect(large.policy!.shift_budget).toMatchObject({accounted_minutes:2000,planned_minutes:1800});
});

it('rejects a planned fund above the accounted fund without silently clipping either',()=>{
  const form=changeCapacityForm(configured(),{plannedMinutes:'601'}),result=serializePolicyForm(form);
  expect(result.policy).toBeNull();
  expect(result.errors.accountedMinutes).toBeTruthy();expect(result.errors.plannedMinutes).toBeTruthy();
  expect(form.accountedMinutes).toBe('600');expect(form.plannedMinutes).toBe('601');
});

it('preserves both local branches across mode changes but submits only the selected one',()=>{
  const original=configured();
  const daily=changeCapacityForm(original,{mode:'daily',dailyHours:'8.500'});
  const sent=serializePolicyForm(daily).policy!;
  expect(sent.capacity_hours_per_24h).toBe('8.500');
  expect(sent.shift_budget??null).toBeNull();
  const returned=changeCapacityForm(daily,{mode:'shift'});
  expect(returned).toMatchObject({dailyHours:'8.500',accountedMinutes:'600',plannedMinutes:'450',chargeAllKnownIntervals:true});
  expect(serializePolicyForm(returned).policy).toMatchObject({capacity_hours_per_24h:null,shift_budget:{planned_minutes:450}});
  expect(original.dailyHours).toBe('');
});

it.each([
  {mode:'daily' as const},{accountedMinutes:'1300'},{plannedMinutes:'870'},
  {capacityRef:'TEST ONLY another source'},{chargeAllKnownIntervals:false},
])('withdraws confirmation on capacity change %j, without changing access or day/night',fields=>{
  const policy={...shiftPolicy,day_start_minute:480,night_start_minute:1200};
  const form=changeCapacityForm(policyForm(policy),fields);
  expect(form.policy).toMatchObject({capacity_confirmed:false,capacity_status:'provisional',
    access_status:policy.access_status,access_mode:policy.access_mode,access_ref:policy.access_ref,
    day_start_minute:480,night_start_minute:1200});
  expect(policy.capacity_confirmed).toBe(true);
});

it('does not automatically restore confirmation after returning to the original numbers',()=>{
  const changed=changeCapacityForm(policyForm(shiftPolicy),{plannedMinutes:'870'});
  const restored=changeCapacityForm(changed,{plannedMinutes:'880'});
  expect(serializePolicyForm(restored).policy).toMatchObject({capacity_confirmed:false,capacity_status:'provisional'});
});

it('requires a source for confirmed capacity and refuses incoherent confirmation flags',()=>{
  const form=configured();
  const noSource=serializePolicyForm({...form,policy:{...form.policy,capacity_ref:' ',capacity_confirmed:true,capacity_status:'confirmed'}});
  expect(noSource.policy).toBeNull();expect(noSource.errors.capacityRef).toBeTruthy();
  const incoherent=serializePolicyForm({...form,policy:{...form.policy,capacity_confirmed:true,capacity_status:'provisional'}});
  expect(incoherent.policy).toBeNull();expect(incoherent.errors.capacityStatus).toBeTruthy();
});

it.each(['0.001','1E-3','1E+1','.5','24.000','0.0010000',' 1E+1 ','\t.5\n','+0.5','1_0'])('preserves an allowed daily decimal representation %j',dailyHours=>{
  const result=serializePolicyForm(changeCapacityForm(policyForm(newPolicy()),{mode:'daily',dailyHours}));
  expect(result.errors).toEqual({});expect(result.policy!.capacity_hours_per_24h).toBe(dailyHours);
});

it.each(['','0','-1','24.001','0.0010000000000000000001','1e10000000','1e-10000000','1 0'])('rejects invalid daily capacity %j exactly',dailyHours=>{
  const result=serializePolicyForm(changeCapacityForm(policyForm(newPolicy()),{mode:'daily',dailyHours}));
  expect(result.policy).toBeNull();expect(result.errors.dailyHours).toBeTruthy();
});

it('clears the selected capacity explicitly in unknown mode without forgetting local drafts',()=>{
  const form=changeCapacityForm(configured(),{mode:'unknown'});
  const result=serializePolicyForm(form);
  expect(result.errors).toEqual({});
  expect(result.policy).toMatchObject({capacity_hours_per_24h:null,capacity_confirmed:false,capacity_status:'unknown'});
  expect(result.policy!.shift_budget??null).toBeNull();
  expect(form).toMatchObject({accountedMinutes:'600',plannedMinutes:'450',chargeAllKnownIntervals:true});
});

it('isolates mutable nested DTO copies in both the form and serialized result',()=>{
  const original={...shiftPolicy,access_mode:'weekly' as const,service_windows:[{weekday:1,start_minute:480,end_minute:600}]};
  const form=policyForm(original);
  form.policy.service_windows![0].start_minute=500;
  form.policy.shift_budget!.planned_minutes=860;
  expect(original.service_windows[0].start_minute).toBe(480);
  expect(original.shift_budget!.planned_minutes).toBe(880);
  const result=serializePolicyForm(form).policy!;
  result.service_windows![0].start_minute=510;
  result.shift_budget!.planned_minutes=850;
  expect(form.policy.service_windows![0].start_minute).toBe(500);
  expect(form.policy.shift_budget!.planned_minutes).toBe(860);
  expect(original.shift_budget!.planned_minutes).toBe(880);
});

it('shows only a valid shift difference even before booking consent, never a negative or fake zero',()=>{
  expect(shiftReserveMinutes(changeCapacityForm(configured(),{chargeAllKnownIntervals:false}))).toBe(150);
  expect(shiftReserveMinutes(changeCapacityForm(configured(),{plannedMinutes:'600'}))).toBe(0);
  expect(shiftReserveMinutes(changeCapacityForm(configured(),{plannedMinutes:'601'}))).toBeNull();
  expect(shiftReserveMinutes(changeCapacityForm(configured(),{plannedMinutes:''}))).toBeNull();
  expect(shiftReserveMinutes(changeCapacityForm(configured(),{mode:'daily'}))).toBeNull();
});

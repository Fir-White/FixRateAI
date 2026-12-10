import {beforeEach,expect,it} from 'vitest';
import {newComponentForm} from '@/features/equipment/componentLifecycleForm';
import {buildLifecycleAttempt,readLifecycleDraft,writeLifecycleDraft} from '@/features/equipment/componentLifecycleDraft';

const target={kind:'replace' as const,id:'22222222-2222-4222-8222-222222222222'};
const key='11111111-1111-4111-8111-111111111111';
const initial={position_code:'filter',name:'Фильтр',part_number:null,serial_number:null,installed_on:'2026-12-10',
  usage_unit:'hour' as const,initial_usage:'0',resource_limit:null,resource_basis:null};
beforeEach(()=>sessionStorage.clear());
it('retains raw invalid input and the original replacement base without dispatch',()=>{
  const form=newComponentForm(initial,4);form.count='broken';form.mode='calendar';form.reason='Черновик';
  expect(writeLifecycleDraft('chief:site',target,{form,attempt:null})).toBe('');
  expect(readLifecycleDraft('chief:site',target).draft).toEqual({form,attempt:null});
  expect(readLifecycleDraft('other:site',target).draft).toBeNull();
});
it('restores the complete immutable replacement body, outer date, key and base',()=>{
  const form={...newComponentForm(initial,4),mode:'calendar',count:'6',calendarUnit:'month',edge:'clip',basis:'Паспорт',reason:'Замена'};
  const attempt=buildLifecycleAttempt(form,target,key);
  expect(attempt).not.toBeNull();
  expect(attempt?.body).toMatchObject({idempotency_key:key,expected_revision:4,removed_on:'2026-12-10',
    replacement:{calendar_resource:{anchor_on:null,count:6,unit:'month'}}});
  expect(writeLifecycleDraft('chief:site',target,{form,attempt})).toBe('');
  const stored=readLifecycleDraft('chief:site',target).draft!;
  expect(stored.attempt).toEqual(attempt);
  expect((stored.attempt?.body as {replacement:unknown}).replacement).not.toHaveProperty('idempotency_key');
});
it('rejects a mismatched path or corrupted noncanonical wire snapshot, not an endless 422 retry',()=>{
  const form=newComponentForm(initial,4);form.reason='Замена';
  const attempt=buildLifecycleAttempt(form,target,key)!;
  const draft={form,attempt};
  writeLifecycleDraft('chief:site',target,draft);
  const storageKey=sessionStorage.key(0)!;
  sessionStorage.setItem(storageKey,JSON.stringify({...draft,attempt:{...attempt,targetId:'33333333-3333-4333-8333-333333333333'}}));
  expect(readLifecycleDraft('chief:site',target).draft).toBeNull();
  sessionStorage.setItem(storageKey,JSON.stringify({...draft,attempt:{...attempt,body:{...attempt.body,removed_on:''}}}));
  const corrupt=readLifecycleDraft('chief:site',target);
  expect(corrupt.draft).toBeNull();expect(corrupt.warning).toBeTruthy();
});
it.each(['install','replace','resource'] as const)('every successfully written %s pending snapshot is accepted by its own reader',kind=>{
  const context={...target,kind},form=newComponentForm(initial,4);
  form.name='Насос'+' '.repeat(5000);form.reason='Подтверждённая замена';
  const attempt=buildLifecycleAttempt(form,context,key);
  expect(attempt).not.toBeNull();
  const draft={form,attempt};
  expect(writeLifecycleDraft('chief:site',context,draft)).toBe('');
  expect(readLifecycleDraft('chief:site',context)).toEqual({draft,warning:''});
});

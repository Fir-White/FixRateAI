import {expect,it} from 'vitest';
import {newComponentForm,serializeComponentForm} from '@/features/equipment/componentLifecycleForm';

const initial={position_code:'bearing',name:'Подшипник',part_number:null,serial_number:null,installed_on:'2026-12-10',
  usage_unit:'hour' as const,initial_usage:'1600',resource_limit:null,resource_basis:null};
it('keeps initial meter usage separate from an explicit unknown-anchor calendar life',()=>{
  const form=newComponentForm(initial,1);
  expect(form.anchor).toBe('');expect(form.calendarUnit).toBe('');expect(form.edge).toBe('');
  Object.assign(form,{mode:'calendar',count:'6',calendarUnit:'month',edge:'clip',basis:'Паспорт, раздел 4'});
  const result=serializeComponentForm(form,'install');
  expect(result.errors).toEqual({});
  expect(result.definition).toMatchObject({initial_usage:'1600.000',resource_limit:null,
    calendar_resource:{format_version:1,unit:'month',count:6,anchor_on:null,month_end_rule:'clip'}});
});
it.each([{count:'1.5'},{count:'-1'},{count:'1e2'},{count:'0'},{calendarUnit:''},{edge:''},
  {anchor:'2027-02-30'},{basis:''}])('never dispatches a previous valid calendar payload for visible invalid input %j',change=>{
  const form={...newComponentForm(initial,1),mode:'calendar',count:'6',calendarUnit:'month',edge:'clip',basis:'Паспорт',...change};
  expect(serializeComponentForm(form,'install').definition).toBeNull();
});
it('keeps legacy numeric precision, scientific notation and no inferred calendar field',()=>{
  const form=newComponentForm({...initial,initial_usage:'1.6e3',resource_limit:'2160',resource_basis:'Паспорт'},1);
  const result=serializeComponentForm(form,'install');
  expect(result.errors).toEqual({});
  expect(result.definition).toMatchObject({initial_usage:'1600.000',resource_limit:'2160.000'});
  expect(result.definition).not.toHaveProperty('calendar_resource');
  form.initialUsage='1600.0001';
  expect(serializeComponentForm(form,'install').definition).toBeNull();
});
it('requires explicit replacement reason and retains its original base revision',()=>{
  const form=newComponentForm(initial,3);
  expect(serializeComponentForm(form,'replace').definition).toBeNull();
  form.reason='Подтверждённая замена';
  expect(serializeComponentForm(form,'replace').errors).toEqual({});
  expect(form.baseRevision).toBe(3);
});
